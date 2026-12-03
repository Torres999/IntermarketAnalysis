from __future__ import annotations

import re
import time
from datetime import date

from scrapling.fetchers import Fetcher

from intermarket_analysis.scrapers.utils import compute_fetch_range
from intermarket_analysis.xlsx_minimal import read_first_sheet_rows

ORIGIN = "https://www.csdata.cn"
REFERRER = "https://www.csdata.cn/cmsmc/cgfb/rzrqsj/rzrqscmrsjtj/index.html"
MARGIN_SERIES_ID = "margin_avg_guarantee_ratio"
MARGIN_HISTORY_START = date(2012, 9, 27)
_HISTORICAL_THROUGH = date(2025, 2, 21)
_CURRENT_FROM = date(2025, 2, 24)

# 2025-02 起由中证数据官网披露；此前在「日度历史数据统计」栏目归档
_CURRENT_SECTION = {
    "index": "/cmsmc/cgfb/rzrqsj/rzrqscmrsjtj/index.html",
    "page": "/cmsmc/cgfb/rzrqsj/rzrqscmrsjtj/d2bb5c19-{page}.html",
}
_HISTORICAL_SECTION = {
    "index": "/cmsmc/cgfb/rzrqsj/rzrqsclssj/rzrqscmrsjtj/index.html",
    "page": "/cmsmc/cgfb/rzrqsj/rzrqsclssj/rzrqscmrsjtj/5cb2feab-{page}.html",
}

_LIST_ITEM_RE = re.compile(
    r'<li><span>(\d{4}-\d{2}-\d{2})</span><a href="([^"]+\.xlsx)"',
    re.IGNORECASE,
)
_TOTAL_PAGES_RE = re.compile(r'totalpage="(\d+)"', re.IGNORECASE)
_RATIO_LABELS = ("平均维持担保比例", "平均担保比例")


def _parse_trade_date(text: str) -> date | None:
    try:
        return date.fromisoformat(text.strip()[:10])
    except ValueError:
        return None


def _normalize_ratio(raw: float) -> float:
    """CSDATA xlsx uses decimal multiplier (e.g. 2.47); dashboard stores percent (247)."""
    if 0 < raw < 20:
        return round(raw * 100.0, 6)
    return round(raw, 6)


def _fetch_list_html(path: str) -> str:
    resp = Fetcher.get(
        f"{ORIGIN}{path}",
        impersonate="chrome",
        timeout=60,
        headers={"Referer": REFERRER},
    )
    raw = resp.body if getattr(resp, "body", None) else b""
    if resp.status != 200 or not raw:
        raise RuntimeError(f"CSDATA list HTTP {resp.status} for {path}")
    return raw.decode("utf-8", errors="replace")


def _parse_listing(html: str) -> list[tuple[date, str]]:
    out: list[tuple[date, str]] = []
    for trade_s, href in _LIST_ITEM_RE.findall(html):
        obs = _parse_trade_date(trade_s)
        if obs is None:
            continue
        out.append((obs, href))
    return out


def _total_pages(html: str) -> int:
    match = _TOTAL_PAGES_RE.search(html)
    if not match:
        return 1
    return max(1, int(match.group(1)))


def _collect_xlsx_links(
    section: dict[str, str],
    start: date,
    end: date,
    *,
    max_pages: int | None = None,
) -> list[tuple[date, str]]:
    """Newest-first listings; stop paging once the page is entirely before ``start``."""
    html = _fetch_list_html(section["index"])
    total = _total_pages(html)
    if max_pages is not None:
        total = min(total, max_pages)

    collected: list[tuple[date, str]] = []
    for page in range(1, total + 1):
        path = section["index"] if page == 1 else section["page"].format(page=page)
        if page > 1:
            html = _fetch_list_html(path)
        page_items = _parse_listing(html)
        if not page_items:
            continue
        page_dates = [d for d, _ in page_items]
        for obs, href in page_items:
            if start <= obs <= end:
                collected.append((obs, href))
        if min(page_dates) < start:
            break
        time.sleep(0.05)
    return collected


def _download_xlsx(href: str) -> bytes:
    url = href if href.startswith("http") else f"{ORIGIN}{href}"
    resp = Fetcher.get(
        url,
        impersonate="chrome",
        timeout=60,
        headers={"Referer": REFERRER},
    )
    raw = resp.body if getattr(resp, "body", None) else b""
    if resp.status != 200 or not raw:
        raise RuntimeError(f"CSDATA xlsx HTTP {resp.status} for {href}")
    return bytes(raw)


def _parse_ratio_from_xlsx(content: bytes) -> float | None:
    rows = read_first_sheet_rows(content)
    for row in rows:
        if len(row) < 3:
            continue
        label = str(row[0]).strip() or str(row[1]).strip()
        if not any(token in label for token in _RATIO_LABELS):
            continue
        raw_text = str(row[2]).strip().replace(",", "")
        if not raw_text:
            return None
        try:
            return _normalize_ratio(float(raw_text))
        except ValueError:
            return None
    return None


def _sections_for_range(start: date, end: date) -> list[dict[str, str]]:
    sections: list[dict[str, str]] = []
    if end >= _CURRENT_FROM:
        sections.append(_CURRENT_SECTION)
    if start <= _HISTORICAL_THROUGH:
        sections.append(_HISTORICAL_SECTION)
    return sections


def fetch_margin_avg_guarantee_ratio(
    start: date,
    end: date,
    *,
    max_list_pages: int | None = None,
) -> list[tuple[date, float]]:
    start = max(start, MARGIN_HISTORY_START)
    if start > end:
        return []

    link_map: dict[date, str] = {}
    for section in _sections_for_range(start, end):
        for obs, href in _collect_xlsx_links(section, start, end, max_pages=max_list_pages):
            link_map[obs] = href

    if not link_map:
        raise RuntimeError("CSDATA: no margin xlsx links in date range")

    dedup: dict[date, float] = {}
    for obs in sorted(link_map):
        ratio = _parse_ratio_from_xlsx(_download_xlsx(link_map[obs]))
        if ratio is None:
            continue
        dedup[obs] = ratio
        time.sleep(0.03)

    if not dedup:
        raise RuntimeError("CSDATA: could not parse margin ratio from xlsx files")
    return sorted(dedup.items(), key=lambda x: x[0])


def fetch_margin_avg_guarantee_ratio_incremental(
    last_obs: date | None,
    end: date | None = None,
) -> list[tuple[date, float]]:
    end = end or date.today()
    if last_obs is None:
        return fetch_margin_avg_guarantee_ratio(MARGIN_HISTORY_START, end)
    start, end = compute_fetch_range(last_obs, end, overlap_days=7)
    if start < MARGIN_HISTORY_START:
        start = MARGIN_HISTORY_START
    # 增量只翻前几页列表即可（倒序披露）
    return fetch_margin_avg_guarantee_ratio(start, end, max_list_pages=5)