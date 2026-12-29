from __future__ import annotations

from datetime import date

from intermarket_analysis.scrapers.official_index import fetch_csi_index
from intermarket_analysis.storage import query_series, upsert_observations

NH_COMPONENTS = ("comm_au", "comm_cu", "comm_sc", "comm_rb")
CSI_COMMODITY_CODE = "H11061"  # 中证商品期货综合指数


def build_nh_commodity_proxy(
    start: date | None,
    end: date | None,
) -> list[tuple[date, float]]:
    """Equal-weight base-100 blend of main domestic futures."""
    data = query_series(list(NH_COMPONENTS), start, end)
    if any(not data.get(sid) for sid in NH_COMPONENTS):
        return []

    maps: dict[str, dict[date, float]] = {}
    for sid in NH_COMPONENTS:
        maps[sid] = {
            date.fromisoformat(str(p["date"])): float(p["value"]) for p in data[sid]
        }

    common = sorted(set.intersection(*(set(m.keys()) for m in maps.values())))
    if not common:
        return []

    base_date = common[0]
    bases = {sid: maps[sid][base_date] for sid in NH_COMPONENTS}
    if any(b == 0 for b in bases.values()):
        return []

    out: list[tuple[date, float]] = []
    for obs in common:
        indexed = [(maps[sid][obs] / bases[sid]) * 100.0 for sid in NH_COMPONENTS]
        out.append((obs, sum(indexed) / len(indexed)))
    return out


def _chain_proxy(proxy: list[tuple[date, float]], stored: dict[date, float]) -> list[tuple[date, float]]:
    """Extend stored official levels with the proxy's returns after the last overlap."""
    overlap = [(obs, val) for obs, val in proxy if obs in stored and val]
    if not overlap:
        return []
    anchor_day, anchor_val = overlap[-1]
    scale = stored[anchor_day] / anchor_val
    return [(obs, val * scale) for obs, val in proxy if obs > anchor_day]


def refresh_nh_commodity_proxy(start: date | None = None, end: date | None = None) -> int:
    """Store the CSI commodity futures composite, falling back to the local blend."""
    end = end or date.today()
    if start is not None:
        try:
            official = fetch_csi_index(CSI_COMMODITY_CODE, start, end)
        except Exception as exc:
            print(f"  -> nh_commodity: official source unavailable ({exc})", flush=True)
            official = []
        if official and (official[0][0] - start).days <= 14:
            return upsert_observations("nh_commodity", official, replace_existing=True)

    points = build_nh_commodity_proxy(start, end)
    if not points:
        return 0
    stored = {
        date.fromisoformat(str(p["date"])): float(p["value"])
        for p in query_series(["nh_commodity"], start, end)["nh_commodity"]
    }
    if stored:
        print("  -> nh_commodity: extending with local composite fallback", flush=True)
        points = _chain_proxy(points, stored)
    return upsert_observations("nh_commodity", points)
