from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Callable

from scrapling.fetchers import Fetcher

from intermarket_analysis.config import SeriesSpec, get_series
from intermarket_analysis.scrapers.official import prefer_official
from intermarket_analysis.scrapers.official_index import fetch_official_index
from intermarket_analysis.scrapers.utils import compute_fetch_range

KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Referer": "https://finance.eastmoney.com/",
}

# Fallback sources for when Eastmoney drops connections.
TENCENT_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
TENCENT_MAX_BARS = 2000
SINA_KLINE_URL = (
    "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "CN_MarketData.getKLineData"
)
SINA_MAX_BARS = 10000

# secid format: market.indexcode (1=SH, 0=SZ)
EASTMONEY_SECID: dict[str, str] = {
    "sse_composite": "1.000001",
    "sse50": "1.000016",
    "csi300": "1.000300",
    "csi500": "1.000905",
    "csi1000": "1.000852",
    "szse_component": "0.399001",
    "chinext": "0.399006",
    "star50": "1.000688",
}

# Set once Eastmoney is unreachable, so later series in the same pass go straight to fallbacks.
_eastmoney_unavailable = False


def reset_eastmoney_availability() -> None:
    global _eastmoney_unavailable
    _eastmoney_unavailable = False


def _parse_klines(text: str, start: date, end: date) -> list[tuple[date, float]]:
    payload = json.loads(text)
    data = payload.get("data") if isinstance(payload, dict) else None
    lines = (data or {}).get("klines") if isinstance(data, dict) else None
    if not isinstance(lines, list):
        return []
    out: list[tuple[date, float]] = []
    for line in lines:
        if not isinstance(line, str) or "," not in line:
            continue
        parts = line.split(",")
        try:
            obs = date.fromisoformat(parts[0])
            close = float(parts[1])
        except (ValueError, IndexError):
            continue
        if start <= obs <= end:
            out.append((obs, close))
    return out


def _get_text(url: str, *, params: dict[str, str], referer: str, retries: int = 2) -> str:
    resp = Fetcher.get(
        url,
        impersonate="chrome",
        timeout=20,
        retries=retries,
        headers={"Referer": referer},
        params=params,
    )
    raw = resp.body if getattr(resp, "body", None) else b""
    if resp.status != 200 or not raw:
        raise RuntimeError(f"HTTP {resp.status} from {url}")
    return raw.decode("utf-8", errors="replace")


def _fetch_eastmoney(secid: str, start: date, end: date) -> list[tuple[date, float]]:
    global _eastmoney_unavailable
    try:
        resp = Fetcher.get(
            KLINE_URL,
            impersonate="chrome",
            timeout=15,
            retries=1,
            headers=HEADERS,
            params={
                "fields1": "f1",
                # f51 = date, f53 = close (f52 is the open)
                "fields2": "f51,f53",
                "klt": "101",
                "fqt": "1",
                "secid": secid,
                "beg": start.strftime("%Y%m%d"),
                "end": end.strftime("%Y%m%d"),
            },
        )
        raw = resp.body if getattr(resp, "body", None) else b""
        if resp.status != 200 or not raw:
            raise RuntimeError(f"Eastmoney kline HTTP {resp.status}")
        return _parse_klines(raw.decode("utf-8", errors="replace"), start, end)
    except Exception:
        _eastmoney_unavailable = True
        raise


def _market_symbol(secid: str) -> str:
    market, code = secid.split(".", 1)
    return ("sh" if market == "1" else "sz") + code


def _parse_tencent(text: str, symbol: str) -> list[tuple[date, float]]:
    payload = json.loads(text)
    data = payload.get("data") if isinstance(payload, dict) else None
    entry = data.get(symbol) if isinstance(data, dict) else None
    bars = (entry.get("day") or entry.get("qfqday")) if isinstance(entry, dict) else None
    if not isinstance(bars, list):
        return []
    out: list[tuple[date, float]] = []
    for bar in bars:
        # [date, open, close, high, low, volume]
        try:
            out.append((date.fromisoformat(bar[0]), float(bar[2])))
        except (ValueError, IndexError, TypeError, KeyError):
            continue
    return out


def _fetch_tencent(secid: str, start: date, end: date) -> list[tuple[date, float]]:
    symbol = _market_symbol(secid)
    out: list[tuple[date, float]] = []
    cursor = end
    while cursor >= start:
        text = _get_text(
            TENCENT_KLINE_URL,
            params={
                "param": f"{symbol},day,{start.isoformat()},{cursor.isoformat()},{TENCENT_MAX_BARS},"
            },
            referer="https://gu.qq.com/",
        )
        bars = [(obs, close) for obs, close in _parse_tencent(text, symbol) if obs <= cursor]
        out.extend((obs, close) for obs, close in bars if obs >= start)
        if len(bars) < TENCENT_MAX_BARS:
            break
        # Tencent returns the most recent bars when the range is too long; page backwards.
        cursor = min(obs for obs, _ in bars) - timedelta(days=1)
    return out


def _parse_sina(text: str, start: date, end: date) -> list[tuple[date, float]]:
    bars = json.loads(text)
    if not isinstance(bars, list):
        return []
    out: list[tuple[date, float]] = []
    for bar in bars:
        if not isinstance(bar, dict):
            continue
        try:
            obs = date.fromisoformat(str(bar.get("day")))
            close = float(bar.get("close"))
        except (ValueError, TypeError):
            continue
        if start <= obs <= end:
            out.append((obs, close))
    return out


def _fetch_sina(secid: str, start: date, end: date) -> list[tuple[date, float]]:
    # Sina only serves the latest N bars, so size the request from today back to start.
    span = (max(date.today(), end) - start).days + 1
    text = _get_text(
        SINA_KLINE_URL,
        params={
            "symbol": _market_symbol(secid),
            "scale": "240",
            "ma": "no",
            "datalen": str(max(1, min(span, SINA_MAX_BARS))),
        },
        referer="https://finance.sina.com.cn/",
    )
    return _parse_sina(text, start, end)


_SOURCES: list[tuple[str, Callable[[str, date, date], list[tuple[date, float]]]]] = [
    ("Eastmoney", _fetch_eastmoney),
    ("Tencent", _fetch_tencent),
    ("Sina", _fetch_sina),
]


def fetch_eastmoney_index(spec: SeriesSpec, start: date, end: date) -> list[tuple[date, float]]:
    """Daily index closes from official sources, falling back to market-data vendors."""
    return prefer_official(
        spec.series_id,
        lambda s, e: fetch_official_index(spec.series_id, s, e),
        lambda s, e: _fetch_vendor_index(spec, s, e),
        start,
        end,
    )


def _fetch_vendor_index(spec: SeriesSpec, start: date, end: date) -> list[tuple[date, float]]:
    """Daily index closes from Eastmoney, falling back to Tencent and then Sina."""
    secid = EASTMONEY_SECID.get(spec.series_id)
    if not secid:
        raise ValueError(f"No Eastmoney secid for {spec.series_id}")
    errors: list[str] = []
    for name, fetch in _SOURCES:
        if fetch is _fetch_eastmoney and _eastmoney_unavailable:
            errors.append("Eastmoney: unavailable earlier in this pass")
            continue
        try:
            rows = fetch(secid, start, end)
        except Exception as exc:
            errors.append(f"{name}: {exc}")
            continue
        if not rows:
            errors.append(f"{name}: no rows")
            continue
        if errors:
            print(f"  -> {spec.series_id}: using {name} fallback", flush=True)
        dedup: dict[date, float] = {obs: val for obs, val in rows}
        return sorted(dedup.items(), key=lambda x: x[0])
    raise RuntimeError(f"All index sources failed for {spec.series_id}: " + "; ".join(errors))


def fetch_eastmoney_index_incremental(
    series_id: str,
    last_obs: date | None,
    end: date | None = None,
) -> list[tuple[date, float]]:
    spec = get_series(series_id)
    if spec.scraper != "eastmoney_index":
        raise ValueError(f"{series_id} is not an eastmoney_index series")
    end = end or date.today()
    start, end = compute_fetch_range(last_obs, end)
    return fetch_eastmoney_index(spec, start, end)
