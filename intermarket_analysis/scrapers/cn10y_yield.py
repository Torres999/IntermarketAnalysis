from __future__ import annotations

import json
import re
import time
from calendar import monthrange
from datetime import date, timedelta

from scrapling.fetchers import Fetcher

from intermarket_analysis.scrapers.official import clip, get_text, to_float
from intermarket_analysis.scrapers.utils import compute_fetch_range

CHINABOND_YIELD_URL = "https://yield.chinabond.com.cn/cbweb-pbc-web/pbc/historyQuery"
CHINABOND_REFERER = "https://yield.chinabond.com.cn/cbweb-pbc-web/pbc/more?locale=cn_ZH"
CHINABOND_CURVE = "中债国债收益率曲线"
CHINABOND_MAX_DAYS = 360

CHINAMONEY_YIELD_URL = "https://www.chinamoney.com.cn/ags/ms/cm-u-bk-currency/ClsYldCurvHis"
REFERER = "https://www.chinamoney.com.cn/chinese/bkcurvclosedyhis/"
BOND_TYPE_GOV = "CYCC000"
TENOR_YEARS = 10.0


def _month_bounds(year: int, month: int) -> tuple[date, date]:
    last = monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last)


def _month_chunks(start: date, end: date) -> list[tuple[date, date]]:
    chunks: list[tuple[date, date]] = []
    y, m = start.year, start.month
    while date(y, m, 1) <= end:
        ms, me = _month_bounds(y, m)
        chunk_start = max(start, ms)
        chunk_end = min(end, me)
        if chunk_start <= chunk_end:
            chunks.append((chunk_start, chunk_end))
        m += 1
        if m > 12:
            m = 1
            y += 1
    return chunks


def _parse_yield_records(payload: dict) -> list[tuple[date, float]]:
    records = payload.get("records") or []
    out: list[tuple[date, float]] = []
    for item in records:
        if not isinstance(item, dict):
            continue
        try:
            tenor = float(str(item.get("yearTermStr", "")).strip())
        except ValueError:
            continue
        if abs(tenor - TENOR_YEARS) > 0.05:
            continue
        raw_date = item.get("newDateValueCN") or item.get("newDateValue") or ""
        text = str(raw_date).strip()
        obs: date | None = None
        if len(text) >= 10 and text[4] == "-":
            obs = date.fromisoformat(text[:10])
        elif len(text) >= 11 and " " in text:
            # e.g. "28 Oct 2026"
            from datetime import datetime

            obs = datetime.strptime(text, "%d %b %Y").date()
        ytext = str(item.get("maturityYieldStr") or "").strip()
        if obs is None or not ytext or ytext == "---":
            continue
        try:
            out.append((obs, float(ytext)))
        except ValueError:
            continue
    return out


def _fetch_month(start: date, end: date) -> list[tuple[date, float]]:
    dedup: dict[date, float] = {}
    page_num = 1
    while page_num <= 30:
        resp = Fetcher.get(
            CHINAMONEY_YIELD_URL,
            impersonate="chrome",
            timeout=60,
            headers={"Referer": REFERER, "Origin": "https://www.chinamoney.com.cn"},
            params={
                "lang": "CN",
                "reference": "1,2,3",
                "bondType": BOND_TYPE_GOV,
                "startDate": start.isoformat(),
                "endDate": end.isoformat(),
                "termId": "1",
                "pageNum": str(page_num),
                "pageSize": "50",
            },
        )
        raw = resp.body if getattr(resp, "body", None) else b""
        if resp.status != 200 or not raw:
            if page_num == 1:
                raise RuntimeError(
                    f"chinamoney yield HTTP {resp.status} ({start}..{end})"
                )
            break
        payload = json.loads(raw.decode("utf-8", errors="replace"))
        if not isinstance(payload, dict):
            raise RuntimeError("Invalid chinamoney yield JSON")
        for obs, value in _parse_yield_records(payload):
            if start <= obs <= end:
                dedup[obs] = value
        # Each page mixes tenors, so a page without the 10Y tenor is not the end.
        meta = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        page_total = int(to_float(meta.get("pageTotal")) or 0)
        if len(payload.get("records") or []) < 50 or (page_total and page_num >= page_total):
            break
        page_num += 1
        time.sleep(0.15)
    return sorted(dedup.items(), key=lambda x: x[0])


INVESTING_YIELD_PAIR_ID = "29227"
INVESTING_YIELD_REFERER = (
    "https://cn.investing.com/rates-bonds/china-10-year-bond-yield-historical-data"
)


def _fetch_investing_historical_http(start: date, end: date) -> list[tuple[date, float]]:
    """Bulk daily yield via Investing JSON API (no browser; ~5Y in one request)."""
    from intermarket_analysis.scrapers.investing_api import (
        historical_api_url,
        parse_investing_historical,
    )

    url = historical_api_url(INVESTING_YIELD_PAIR_ID, start, end)
    resp = Fetcher.get(
        url,
        impersonate="chrome",
        timeout=90,
        headers={
            "Referer": INVESTING_YIELD_REFERER,
            "Origin": "https://cn.investing.com",
            "domain-id": "cn",
        },
    )
    raw = resp.body if getattr(resp, "body", None) else b""
    if resp.status != 200 or not raw:
        return []
    payload = json.loads(raw.decode("utf-8", errors="replace"))
    rows = parse_investing_historical(payload if isinstance(payload, dict) else {})
    return [(obs, val) for obs, val in rows if start <= obs <= end and 0 < val < 15]


def _fetch_investing_recent(start: date, end: date) -> list[tuple[date, float]]:
    from intermarket_analysis.scrapers.investing_api import fetch_investing_history

    return fetch_investing_history(
        INVESTING_YIELD_PAIR_ID,
        start,
        end,
        chart_page=INVESTING_YIELD_REFERER,
        sbcharts_max_value=15.0,
        pd_max_value=15.0,
    )


def _parse_chinabond(html: str) -> list[tuple[date, float]]:
    _, marker, table = html.partition('id="gjqxData"')
    if not marker:
        raise RuntimeError("ChinaBond yield table not found")
    rows = [
        [re.sub(r"<!--.*?-->|<[^>]+>", "", cell, flags=re.S).strip()
         for cell in re.findall(r"<td[^>]*>(.*?)</td>", row, flags=re.S)]
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", table, flags=re.S)
    ]
    header = next((r for r in rows if "10年" in r), None)
    if header is None:
        if 'var flg = "3"' in html:
            return []
        raise RuntimeError("ChinaBond 10Y column not found")
    col = header.index("10年")
    out: list[tuple[date, float]] = []
    for row in rows:
        if len(row) <= col or row[0] != CHINABOND_CURVE:
            continue
        value = to_float(row[col])
        try:
            obs = date.fromisoformat(row[1])
        except ValueError:
            continue
        if value is not None and 0 < value < 15:
            out.append((obs, value))
    return out


def _fetch_chinabond(start: date, end: date) -> list[tuple[date, float]]:
    html = get_text(
        CHINABOND_YIELD_URL,
        params={
            "startDate": start.isoformat(),
            "endDate": end.isoformat(),
            "gjqx": "10",
            "qxId": "hzsylqx",
            "locale": "cn_ZH",
        },
        referer=CHINABOND_REFERER,
        timeout=60,
    )
    return clip(_parse_chinabond(html), start, end)


def _fetch_chinamoney(start: date, end: date) -> list[tuple[date, float]]:
    out: list[tuple[date, float]] = []
    for chunk_start, chunk_end in _month_chunks(start, end):
        out.extend(_fetch_month(chunk_start, chunk_end))
        time.sleep(0.05)
    return out


def _fetch_investing(start: date, end: date) -> list[tuple[date, float]]:
    try:
        rows = _fetch_investing_historical_http(start, end)
    except Exception:
        rows = []
    return rows or clip(_fetch_investing_recent(start, end), start, end)


def fetch_chinabond_yield(start: date, end: date) -> list[tuple[date, float]]:
    """ChinaBond-only 10Y yield history."""
    out: list[tuple[date, float]] = []
    chunk_start = start
    while chunk_start <= end:
        chunk_end = min(end, chunk_start + timedelta(days=CHINABOND_MAX_DAYS - 1))
        out.extend(_fetch_chinabond(chunk_start, chunk_end))
        chunk_start = chunk_end + timedelta(days=1)
    return clip(out, start, end)


def fetch_cn10y_yield(start: date, end: date) -> list[tuple[date, float]]:
    """10Y government bond yield from ChinaBond, then ChinaMoney, then Investing."""
    dedup: dict[date, float] = {}
    chunk_start = start
    while chunk_start <= end:
        chunk_end = min(end, chunk_start + timedelta(days=CHINABOND_MAX_DAYS - 1))
        for name, load in (
            ("ChinaBond", _fetch_chinabond),
            ("ChinaMoney", _fetch_chinamoney),
            ("Investing", _fetch_investing),
        ):
            try:
                rows = clip(load(chunk_start, chunk_end), chunk_start, chunk_end)
            except Exception as exc:
                print(f"  -> cn10y_yield: {name} failed ({exc})", flush=True)
                continue
            if rows:
                if name != "ChinaBond":
                    print(f"  -> cn10y_yield: using {name} for {chunk_start}..{chunk_end}", flush=True)
                dedup.update(rows)
                break
            if name == "ChinaBond" and dedup and (chunk_end - chunk_start).days < 10:
                break  # ChinaBond answered that this short window has no observations
        chunk_start = chunk_end + timedelta(days=1)
    if not dedup:
        raise RuntimeError("No cn10y_yield observations in range")
    return sorted(dedup.items(), key=lambda x: x[0])


def fetch_cn10y_yield_incremental(
    last_obs: date | None,
    end: date | None = None,
) -> list[tuple[date, float]]:
    end = end or date.today()
    start, end = compute_fetch_range(last_obs, end)
    return fetch_cn10y_yield(start, end)
