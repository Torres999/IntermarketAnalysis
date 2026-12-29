"""Shared helpers for preferring official Chinese data sources."""

from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from typing import Any, Callable, Iterator

from scrapling.fetchers import Fetcher

Points = list[tuple[date, float]]
Loader = Callable[[date, date], Points]

# A gap this long at the start of an official series is treated as missing coverage.
HEAD_GAP_DAYS = 14


def http_get(
    url: str,
    *,
    params: dict[str, str] | None = None,
    referer: str | None = None,
    accept: str | None = None,
    timeout: int = 30,
    retries: int = 2,
) -> tuple[int, bytes]:
    headers: dict[str, str] = {}
    if referer:
        headers["Referer"] = referer
    if accept:
        headers["Accept"] = accept
    resp = Fetcher.get(
        url,
        impersonate="chrome",
        timeout=timeout,
        retries=retries,
        headers=headers,
        params=params or {},
    )
    raw = resp.body if getattr(resp, "body", None) else b""
    return resp.status, bytes(raw)


def get_text(url: str, **kwargs: Any) -> str:
    status, raw = http_get(url, **kwargs)
    if status != 200 or not raw:
        raise RuntimeError(f"HTTP {status} from {url}")
    return raw.decode("utf-8", errors="replace")


def get_json(url: str, **kwargs: Any) -> Any:
    kwargs.setdefault("accept", "application/json")
    return json.loads(get_text(url, **kwargs))


def parse_day(value: Any) -> date:
    text = str(value).strip()
    if len(text) == 8 and text.isdigit():
        return datetime.strptime(text, "%Y%m%d").date()
    return date.fromisoformat(text[:10])


def to_float(value: Any) -> float | None:
    try:
        out = float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return out if out == out else None


def clip(points: Any, start: date, end: date) -> Points:
    dedup = {obs: val for obs, val in points if start <= obs <= end}
    return sorted(dedup.items())


@contextmanager
def quiet_fetch_logs() -> Iterator[None]:
    """Suppress per-request INFO lines during bulk downloads."""
    logger = logging.getLogger("scrapling")
    previous = logger.level
    logger.setLevel(max(previous, logging.WARNING))
    try:
        yield
    finally:
        logger.setLevel(previous)


def first_available(
    label: str,
    sources: list[tuple[str, Loader]],
    start: date,
    end: date,
) -> Points:
    """Return rows from the first source that has data; later sources fill an uncovered head."""
    errors: list[str] = []
    for i, (name, load) in enumerate(sources):
        try:
            rows = clip(load(start, end), start, end)
        except Exception as exc:
            errors.append(f"{name}: {exc}")
            continue
        if not rows:
            errors.append(f"{name}: no rows")
            continue
        if errors:
            print(f"  -> {label}: using {name}", flush=True)
        if (rows[0][0] - start).days > HEAD_GAP_DAYS and i + 1 < len(sources):
            try:
                head = first_available(label, sources[i + 1 :], start, rows[0][0] - timedelta(days=1))
                rows = head + rows
            except RuntimeError:
                pass
        return rows
    raise RuntimeError(f"{label}: " + "; ".join(errors))


def prefer_official(
    label: str,
    official: Loader,
    fallback: Loader,
    start: date,
    end: date,
) -> Points:
    """Use official data, taking from ``fallback`` only what the official source lacks."""
    try:
        rows = clip(official(start, end), start, end)
        reason = "no rows"
    except Exception as exc:
        rows, reason = [], str(exc)
    if not rows:
        print(f"  -> {label}: official source unavailable ({reason}); using fallback", flush=True)
        return clip(fallback(start, end), start, end)

    gaps: list[tuple[date, date]] = []
    if (rows[0][0] - start).days > HEAD_GAP_DAYS:
        gaps.append((start, rows[0][0] - timedelta(days=1)))
    # A short lag is normal before the day's official release; a long one means it is stale.
    if (end - rows[-1][0]).days > HEAD_GAP_DAYS:
        gaps.append((rows[-1][0] + timedelta(days=1), end))

    merged = dict(rows)
    for gap_start, gap_end in gaps:
        try:
            extra = clip(fallback(gap_start, gap_end), gap_start, gap_end)
        except Exception:
            continue
        if extra:
            print(f"  -> {label}: filled {len(extra)} missing rows from fallback", flush=True)
            merged.update(extra)
    return sorted(merged.items())
