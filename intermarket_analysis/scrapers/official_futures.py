"""Main-contract futures series built from exchange daily settlement files."""

from __future__ import annotations

import csv
import io
import json
import re
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta

from intermarket_analysis.scrapers.official import Points, http_get, quiet_fetch_logs, to_float

CFFEX_DAILY_URL = "http://www.cffex.com.cn/sj/hqsj/rtj/{ym}/{dd}/{ymd}_1.csv"
SHFE_DAILY_URL = "https://www.shfe.com.cn/data/tradedata/future/dailydata/kx{ymd}.dat"
INE_DAILY_URL = "https://www.ine.cn/data/tradedata/future/dailydata/kx{ymd}.dat"

# product -> exchanges that publish it, in priority order
PRODUCT_EXCHANGES: dict[str, tuple[str, ...]] = {
    "IF": ("cffex",),
    "IH": ("cffex",),
    "IC": ("cffex",),
    "IM": ("cffex",),
    "T": ("cffex",),
    "AU": ("shfe",),
    "CU": ("shfe",),
    "RB": ("shfe",),
    "SC": ("ine", "shfe"),
}

_CFFEX_CONTRACT = re.compile(r"(IF|IH|IC|IM|T)(\d{4})")
_WORKERS = 6
_MAX_FAILURES = 20


@dataclass(frozen=True)
class Contract:
    code: str
    open_interest: float
    volume: float
    close: float
    settle: float | None


# exchange -> day -> product -> main contract. An empty dict marks a non-trading day.
_CACHE: dict[str, dict[date, dict[str, Contract]]] = {}
_FAILED: dict[str, set[date]] = {}


def reset_futures_cache() -> None:
    _CACHE.clear()
    _FAILED.clear()


def _main_contracts(contracts: dict[str, list[Contract]]) -> dict[str, Contract]:
    return {
        product: max(items, key=lambda c: (c.open_interest, c.volume))
        for product, items in contracts.items()
        if items
    }


def _contract(code: str, oi: object, volume: object, close: object, settle: object) -> Contract | None:
    close_v = to_float(close)
    if not close_v or close_v <= 0:
        return None
    settle_v = to_float(settle)
    return Contract(
        code=code,
        open_interest=to_float(oi) or 0.0,
        volume=to_float(volume) or 0.0,
        close=close_v,
        settle=settle_v if settle_v and settle_v > 0 else None,
    )


def parse_cffex_csv(text: str) -> dict[str, Contract]:
    rows = csv.reader(io.StringIO(text))
    header = [h.strip() for h in next(rows, [])]
    contracts: dict[str, list[Contract]] = {}
    for row in rows:
        if not row:
            continue
        code = row[0].strip()
        match = _CFFEX_CONTRACT.fullmatch(code)
        if not match:
            continue
        rec = dict(zip(header, (cell.strip() for cell in row)))
        contract = _contract(code, rec.get("持仓量"), rec.get("成交量"), rec.get("今收盘"), rec.get("今结算"))
        if contract:
            contracts.setdefault(match.group(1), []).append(contract)
    return _main_contracts(contracts)


def parse_shfe_json(payload: dict) -> dict[str, Contract]:
    contracts: dict[str, list[Contract]] = {}
    for item in payload.get("o_curinstrument") or []:
        if not isinstance(item, dict):
            continue
        product = str(item.get("PRODUCTGROUPID") or "").strip().upper()
        month = str(item.get("DELIVERYMONTH") or "").strip()
        if product not in PRODUCT_EXCHANGES or not month.isdigit():
            continue
        contract = _contract(
            product + month,
            item.get("OPENINTEREST"),
            item.get("VOLUME"),
            item.get("CLOSEPRICE"),
            item.get("SETTLEMENTPRICE"),
        )
        if contract:
            contracts.setdefault(product, []).append(contract)
    return _main_contracts(contracts)


def _load_day(exchange: str, day: date) -> dict[str, Contract]:
    ymd = day.strftime("%Y%m%d")
    if exchange == "cffex":
        url = CFFEX_DAILY_URL.format(ym=ymd[:6], dd=ymd[6:], ymd=ymd)
        status, raw = http_get(url, referer="http://www.cffex.com.cn/", timeout=20)
        if status == 404:
            return {}
        if status != 200:
            raise RuntimeError(f"CFFEX HTTP {status} for {day}")
        text = raw.decode("gbk", errors="replace")
        if "合约代码" in text[:200]:
            return parse_cffex_csv(text)
        if "404_bg.gif" in text or "error_404" in text:
            return {}  # no file is published for non-trading days
        raise RuntimeError(f"Unexpected CFFEX response for {day}")

    template, referer = (
        (SHFE_DAILY_URL, "https://www.shfe.com.cn/")
        if exchange == "shfe"
        else (INE_DAILY_URL, "https://www.ine.cn/")
    )
    status, raw = http_get(template.format(ymd=ymd), referer=referer, timeout=20)
    if status == 404:
        return {}
    if status != 200:
        raise RuntimeError(f"{exchange.upper()} HTTP {status} for {day}")
    payload = json.loads(raw.decode("utf-8", errors="replace"))
    if not isinstance(payload, dict) or "o_curinstrument" not in payload:
        raise RuntimeError(f"Unexpected {exchange.upper()} payload for {day}")
    return parse_shfe_json(payload)


def _weekdays(start: date, end: date) -> list[date]:
    days = (start + timedelta(days=i) for i in range((end - start).days + 1))
    return [d for d in days if d.weekday() < 5]


def _ensure_days(exchange: str, start: date, end: date) -> None:
    cache = _CACHE.setdefault(exchange, {})
    failed = _FAILED.setdefault(exchange, set())
    todo = [d for d in _weekdays(start, end) if d not in cache and d not in failed]
    if not todo:
        return
    if len(todo) > 60:
        print(f"  -> downloading {len(todo)} {exchange.upper()} daily files …", flush=True)

    def attempt(day: date) -> tuple[date, dict[str, Contract] | None]:
        try:
            return day, _load_day(exchange, day)
        except Exception:
            return day, None

    with quiet_fetch_logs(), ThreadPoolExecutor(max_workers=_WORKERS) as pool:
        # Work in batches so an outage stops the download early.
        for i in range(0, len(todo), _WORKERS * 10):
            batch = todo[i : i + _WORKERS * 10]
            for day, result in pool.map(attempt, batch):
                if result is None:
                    failed.add(day)
                else:
                    cache[day] = result
            if len(failed) > _MAX_FAILURES:
                failed.update(todo[i + len(batch) :])
                break


def fetch_official_futures(
    product: str,
    start: date,
    end: date,
    *,
    field: str = "close",
) -> tuple[Points, list[date]]:
    """Return the main-contract series and the days that could not be downloaded."""
    product = product.upper()
    exchanges = PRODUCT_EXCHANGES[product]
    series: dict[date, float] = {}
    missing: list[date] = _weekdays(start, end)
    # Reuse days another exchange publishing the same contracts has already supplied.
    for exchange in exchanges[1:]:
        cached = _CACHE.get(exchange, {})
        primary = _CACHE.setdefault(exchanges[0], {})
        for day in missing:
            if day in cached and day not in primary:
                primary[day] = cached[day]
    for exchange in exchanges:
        if not missing:
            break
        _ensure_days(exchange, missing[0], missing[-1])
        cache = _CACHE.get(exchange, {})
        still_missing: list[date] = []
        for day in missing:
            contracts = cache.get(day)
            if contracts is None:
                still_missing.append(day)
                continue
            contract = contracts.get(product)
            if contract is None:
                continue
            value = contract.settle if field == "settle" else contract.close
            if value is not None:
                series[day] = value
        missing = still_missing
    if not series and missing:
        raise RuntimeError(f"Exchange data unavailable for {product}")
    return sorted(series.items()), missing


def fetch_complete_official_futures(
    product: str, start: date, end: date, *, field: str = "close"
) -> Points:
    rows, missing = fetch_official_futures(product, start, end, field=field)
    if missing:
        raise RuntimeError(f"{len(missing)} exchange days missing for {product}")
    return rows
