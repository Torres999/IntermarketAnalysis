"""Daily index closes from Chinese exchanges and index providers."""

from __future__ import annotations

from datetime import date, timedelta
from functools import partial

from intermarket_analysis.scrapers.official import (
    Points,
    clip,
    first_available,
    get_json,
    parse_day,
    to_float,
)

SSE_KLINE_URL = "https://yunhq.sse.com.cn:32042/v1/sh1/dayk/{code}"
CSI_PERF_URL = "https://www.csindex.com.cn/csindex-home/perf/index-perf"
CNI_DAILY_URL = "https://www.cnindex.com.cn/market/market/getIndexDailyDataWithDataFormat"
SZSE_HISTORY_URL = "https://www.szse.cn/api/market/ssjjhq/getHistoryData"

# series_id -> (index code, official sources in priority order)
OFFICIAL_INDEX: dict[str, tuple[str, tuple[str, ...]]] = {
    "sse_composite": ("000001", ("sse", "csi")),
    "sse50": ("000016", ("sse", "csi")),
    "star50": ("000688", ("sse", "csi")),
    "csi300": ("000300", ("csi", "sse")),
    "csi500": ("000905", ("csi", "sse")),
    "csi1000": ("000852", ("csi", "sse")),
    "szse_component": ("399001", ("cni", "szse")),
    "chinext": ("399006", ("cni", "szse")),
}


def fetch_sse_index(code: str, start: date, end: date) -> Points:
    """Shanghai Stock Exchange daily bars: [date, open, high, low, close, volume, amount]."""
    span = (max(date.today(), end) - start).days + 2
    payload = get_json(
        SSE_KLINE_URL.format(code=code),
        params={"begin": str(-span), "end": "-1", "period": "day"},
        referer="https://www.sse.com.cn/",
    )
    out: Points = []
    for bar in payload.get("kline") or []:
        try:
            close = to_float(bar[4])
            if close and close > 0:
                out.append((parse_day(bar[0]), close))
        except (ValueError, IndexError, TypeError):
            continue
    return clip(out, start, end)


def fetch_csi_index(code: str, start: date, end: date) -> Points:
    """China Securities Index Co. daily performance."""
    # CSI labels a copy of the next trading day with the query start date when that
    # date is not a trading day, so query from earlier and drop that first row.
    query_start = start - timedelta(days=1)
    payload = get_json(
        CSI_PERF_URL,
        params={
            "indexCode": code,
            "startDate": query_start.strftime("%Y%m%d"),
            "endDate": end.strftime("%Y%m%d"),
        },
        referer="https://www.csindex.com.cn/",
    )
    out: Points = []
    for item in payload.get("data") or []:
        if not isinstance(item, dict):
            continue
        close = to_float(item.get("close"))
        try:
            obs = parse_day(item.get("tradeDate"))
        except ValueError:
            continue
        if close and close > 0 and obs.weekday() < 5:
            out.append((obs, close))
    return clip(out, start, end)


def fetch_cni_index(code: str, start: date, end: date) -> Points:
    """Shenzhen Securities Information Co. (CNI) daily index data."""
    payload = get_json(
        CNI_DAILY_URL,
        params={
            "indexCode": code,
            "startDate": start.isoformat(),
            "endDate": end.isoformat(),
            "frequency": "day",
        },
        referer="https://www.cnindex.com.cn/",
    )
    data = payload.get("data") or {}
    columns = data.get("item") or []
    if "timestamp" not in columns or "close" not in columns:
        return []
    day_idx, close_idx = columns.index("timestamp"), columns.index("close")
    out: Points = []
    for bar in data.get("data") or []:
        try:
            close = to_float(bar[close_idx])
            if close and close > 0:
                out.append((parse_day(bar[day_idx]), close))
        except (ValueError, IndexError, TypeError):
            continue
    return clip(out, start, end)


def fetch_szse_index(code: str, start: date, end: date) -> Points:
    """Shenzhen Stock Exchange daily bars (about the latest 200 trading days)."""
    payload = get_json(
        SZSE_HISTORY_URL,
        params={"cycleType": "32", "marketId": "1", "code": code},
        referer="https://www.szse.cn/",
    )
    out: Points = []
    for bar in (payload.get("data") or {}).get("picupdata") or []:
        # [date, open, close, low, high, ...]
        try:
            close = to_float(bar[2])
            if close and close > 0:
                out.append((parse_day(bar[0]), close))
        except (ValueError, IndexError, TypeError):
            continue
    return clip(out, start, end)


_LOADERS = {
    "sse": ("SSE", fetch_sse_index),
    "csi": ("CSIndex", fetch_csi_index),
    "cni": ("CNIndex", fetch_cni_index),
    "szse": ("SZSE", fetch_szse_index),
}


def fetch_official_index(series_id: str, start: date, end: date) -> Points:
    if series_id not in OFFICIAL_INDEX:
        raise ValueError(f"No official index source for {series_id}")
    code, sources = OFFICIAL_INDEX[series_id]
    loaders = [(_LOADERS[key][0], partial(_LOADERS[key][1], code)) for key in sources]
    return first_available(series_id, loaders, start, end)
