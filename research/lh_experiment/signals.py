from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

SPOT_COLUMNS = ["quote_date", "published_at", "region", "price", "unit", "series_id", "source"]


def load_spot(path: Path | None, series_id: str) -> pd.DataFrame:
    if path is None:
        return pd.DataFrame(columns=SPOT_COLUMNS)
    frame = pd.read_csv(path, encoding="utf-8-sig", dtype=str)
    if not set(SPOT_COLUMNS) <= set(frame):
        raise ValueError(f"Spot CSV requires {SPOT_COLUMNS}")
    if frame.empty:
        return frame
    if frame[SPOT_COLUMNS].isna().any().any():
        raise ValueError("Spot CSV cannot contain missing required values")
    frame["quote_date"] = pd.to_datetime(frame.quote_date, format="%Y-%m-%d", errors="raise")
    for value in frame.published_at:
        if pd.Timestamp(value).tzinfo is None:
            raise ValueError(
                "published_at requires explicit timezone, e.g. 2025-03-07T10:00:00+08:00"
            )
    frame["published_at"] = pd.to_datetime(frame.published_at, utc=True).dt.tz_convert(
        "Asia/Shanghai"
    )
    frame["price"] = pd.to_numeric(frame.price, errors="raise")
    if not np.isfinite(frame.price).all() or (frame.price <= 0).any():
        raise ValueError("Spot prices must be finite and positive")
    if (frame.published_at.dt.tz_localize(None).dt.normalize() < frame.quote_date).any():
        raise ValueError("Publication cannot precede quote_date")
    if frame.duplicated(["series_id", "region", "unit", "quote_date", "published_at"]).any():
        raise ValueError("Duplicate point-in-time spot observation")
    frame = frame.loc[frame.series_id.eq(series_id) & frame.region.eq("河南")].copy()
    if frame.empty:
        raise ValueError(f"CSV contains no 河南 observations for series_id={series_id!r}")
    if not frame.unit.isin(["元/公斤", "元/千克", "元/吨", "CNY/kg", "CNY/tonne"]).all():
        raise ValueError(
            "Spot unit must explicitly be CNY/kg or CNY/tonne (Chinese labels also accepted)"
        )
    if not frame.empty and (frame.unit.nunique() != 1 or frame.source.nunique() != 1):
        raise ValueError("A spot series must have one unchanged source and unit; split series_id")
    return frame.sort_values(["quote_date", "published_at"])


def spot_condition(spot: pd.DataFrame, signal_time: pd.Timestamp) -> dict:
    result = {
        f"spot_{period}_{key}": None for period in ("current", "previous") for key in SPOT_COLUMNS
    }
    result.update(spot_status="missing", spot_reason="no_visible_quote")
    if spot.empty:
        return result
    visible = spot.loc[
        (spot.published_at <= signal_time)
        & (spot.quote_date <= signal_time.tz_localize(None).normalize())
    ]
    if visible.empty:
        return result
    # First choose the latest quote date, then its latest revision visible at signal time.
    current = visible.sort_values(["quote_date", "published_at"]).iloc[-1]
    for key in SPOT_COLUMNS:
        result[f"spot_current_{key}"] = current[key]
    if (signal_time.date() - current.quote_date.date()).days > 7:
        return {**result, "spot_reason": "latest_quote_older_than_7_days"}
    previous = visible.loc[visible.quote_date.eq(current.quote_date - pd.Timedelta(days=7))]
    if previous.empty:
        return {**result, "spot_reason": "no_same_series_quote_exactly_7_days_earlier"}
    previous = previous.sort_values("published_at").iloc[-1]
    for key in SPOT_COLUMNS:
        result[f"spot_previous_{key}"] = previous[key]
    return {
        **result,
        "spot_status": "pass" if current.price > previous.price else "filtered",
        "spot_reason": "higher_than_previous_week"
        if current.price > previous.price
        else "not_higher",
    }


def macd(frame: pd.DataFrame) -> pd.DataFrame:
    # Causal recursive EMA, seeded with first observed close, with 60-bar burn-in.
    result = pd.DataFrame(index=frame.index)
    result["dif"] = (
        frame.close.ewm(span=12, adjust=False).mean()
        - frame.close.ewm(span=26, adjust=False).mean()
    )
    result["dea"] = result.dif.ewm(span=9, adjust=False).mean()
    result["cross"] = (result.dif > result.dea) & (result.dif.shift() <= result.dea.shift())
    result.loc[result.index[:59], "cross"] = False
    return result


def build_signals(bars, calendar, start, end, spot, hold_sessions=10) -> pd.DataFrame:
    sessions = pd.DatetimeIndex(calendar.trading_days(start, end))
    rows = []
    for code, frame in sorted(bars.items()):
        values = macd(frame)
        delivery_start = pd.Timestamp(year=2000 + int(code[2:4]), month=int(code[4:]), day=1)
        for day in values.index[values.cross]:
            if day < sessions[0] or day > sessions[-1]:
                continue
            idx = sessions.get_indexer([day])[0]
            entry_idx, exit_idx = idx + 1, idx + 1 + hold_sessions
            reason = "eligible"
            entry = sessions[entry_idx] if entry_idx < len(sessions) else pd.NaT
            exit_day = sessions[exit_idx] if exit_idx < len(sessions) else pd.NaT
            if pd.isna(exit_day):
                reason = "insufficient_remaining_test_sessions"
            elif exit_day >= delivery_start:
                reason = "scheduled_exit_reaches_delivery_month"
            signal_time = day.tz_localize("Asia/Shanghai") + pd.Timedelta(hours=15)
            rows.append(
                {
                    "signal_id": f"{code}_{day:%Y%m%d}",
                    "contract": code,
                    "signal_date": day,
                    "signal_time": signal_time,
                    "dif": values.at[day, "dif"],
                    "dea": values.at[day, "dea"],
                    "planned_entry_date": entry,
                    "planned_exit_date": exit_day,
                    "eligibility": reason,
                    **spot_condition(spot, signal_time),
                }
            )
    return pd.DataFrame(rows).sort_values(["signal_date", "contract"]).reset_index(drop=True)
