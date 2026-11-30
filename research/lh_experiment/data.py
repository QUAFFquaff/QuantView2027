from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests

from quantview.data.repository import Repository
from quantview.domain.rules import parse_contract_code
from quantview.operations.calendar import TradingCalendar, natural_days

ROOT = Path(__file__).resolve().parents[2]
RESEARCH = ROOT / "research"
SINA_URL = (
    "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/"
    "var%20_V21052021_4_12=/InnerFuturesNewService.getDailyKLine"
)
FIELDS = {
    "d": "date",
    "o": "open",
    "h": "high",
    "l": "low",
    "c": "close",
    "v": "volume",
    "p": "open_interest",
    "s": "settlement",
}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def validate_bars(frame: pd.DataFrame) -> pd.DataFrame:
    frame = frame.copy()
    frame["date"] = pd.to_datetime(frame["date"], errors="raise").dt.normalize()
    if frame.empty or frame["date"].duplicated().any():
        raise ValueError("Empty or duplicate daily bars")
    for field in ("open", "high", "low", "close", "settlement", "volume", "open_interest"):
        frame[field] = pd.to_numeric(frame[field], errors="raise")
        if not np.isfinite(frame[field]).all() or (frame[field] < 0).any():
            raise ValueError(f"Invalid {field}; raw source retained")
    if (frame[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError("Zero OHLC price; raw source retained")
    # Sina has zero settlements on 2024-09-25 for several LH contracts.
    # Keep their valid closes for MACD warm-up, but never manufacture a settlement.
    frame.loc[frame.settlement.eq(0), "settlement"] = np.nan
    if (
        (frame.high < frame[["open", "close", "low"]].max(axis=1))
        | (frame.low > frame[["open", "close", "high"]].min(axis=1))
    ).any():
        raise ValueError("Inconsistent OHLC; raw source retained")
    return frame.sort_values("date").set_index("date")


def load_contract(code: str, data_dir: Path, *, fetch: bool = False) -> tuple[pd.DataFrame, dict]:
    instrument = parse_contract_code(code, multiplier=16, price_tick=5)
    if instrument.product != "LH" or instrument.delivery_month not in (1, 3, 5, 7, 9, 11):
        raise ValueError(f"Only actual LH YYMM contracts accepted: {code}")
    directory = data_dir / code
    pointer = directory / "latest.json"
    if pointer.exists():
        meta = json.loads(pointer.read_text(encoding="utf-8"))
        payload = (directory / meta["file"]).read_bytes()
        if sha256(payload) != meta["sha256"]:
            raise ValueError(f"Cached data hash mismatch: {code}")
        if meta["format"] == "sina_jsonp":
            rows = json.loads(payload.decode("utf-8").split("=(", 1)[1].rsplit(");", 1)[0])
            frame = pd.DataFrame(rows).rename(columns=FIELDS)
        else:
            import io

            frame = pd.read_csv(io.BytesIO(payload))
        return validate_bars(frame), meta

    # Reuse the dashboard repository read API, without initialize/upsert/config loading.
    database = ROOT / "data/warehouse/quantview.duckdb"
    repository_error = None
    if database.exists():
        try:
            local = Repository(database).query(
                "SELECT trade_date AS date,open,high,low,close,settlement,volume,open_interest,"
                "source,quality_flags FROM futures_daily WHERE instrument_id=? ORDER BY trade_date",
                [instrument.instrument_id],
            )
            if not local.empty:
                if local.quality_flags.str.contains("settlement_filled_from_close").any():
                    raise ValueError("Local settlement was filled from close; not suitable here")
                payload = local.to_csv(index=False).encode("utf-8")
                meta = {
                    "source": "quantview_duckdb_read_only",
                    "format": "csv",
                    "database": str(database),
                    "source_values": sorted(local.source.unique()),
                }
        except Exception as exc:
            repository_error = f"{type(exc).__name__}: {exc}"
            local = pd.DataFrame()
    else:
        local = pd.DataFrame()
    if local.empty:
        if not fetch:
            raise FileNotFoundError(
                f"No cached/repository {code}. Run with --fetch. {repository_error or ''}"
            )
        response = requests.get(SINA_URL, params={"symbol": code, "type": "2021_04_12"}, timeout=30)
        response.raise_for_status()
        payload = response.content
        meta = {
            "source": "sina_daily_same_endpoint_as_AkshareSinaAdapter",
            "format": "sina_jsonp",
            "url": response.url,
            "repository_error": repository_error,
        }
    digest = sha256(payload)
    filename = f"{digest}.{'txt' if meta['format'] == 'sina_jsonp' else 'csv'}"
    directory.mkdir(parents=True, exist_ok=True)
    (directory / filename).write_bytes(payload)
    meta.update(
        contract=code,
        instrument_id=instrument.instrument_id,
        sha256=digest,
        file=filename,
        fetched_at=datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
    )
    # Publish metadata even if normalization fails, so the raw response stays reviewable.
    write_json(pointer, meta)
    return load_contract(code, data_dir)


def research_calendar() -> tuple[TradingCalendar, dict]:
    path = RESEARCH / "calendar_holidays.json"
    notices = json.loads(path.read_text(encoding="utf-8"))
    days, provenance = {}, {}
    for key, notice in notices.items():
        if not key.isdigit():
            continue
        year = int(key)
        closed = {
            d
            for a, b in notice["closed_ranges"]
            for d in natural_days(date.fromisoformat(a), date.fromisoformat(b))
        }
        for day in natural_days(date(year, 1, 1), date(year, 12, 31)):
            days[day] = day.weekday() < 5 and day not in closed
            provenance[day] = {"source": notice["source_url"], "source_version": notice["notice"]}
    return TradingCalendar("DCE", days, provenance), {
        "sha256": sha256(path.read_bytes()),
        "notices": notices,
    }


def audit_calendar(bars: dict[str, pd.DataFrame], calendar: TradingCalendar) -> list[dict]:
    audit = []
    for code, frame in bars.items():
        start, end = frame.index.min().date(), frame.index.max().date()
        expected = set(calendar.trading_days(start, end))
        observed = set(frame.index.date)
        extra = sorted(observed - expected)
        missing = sorted(expected - observed)
        audit.append(
            {
                "contract": code,
                "start": start,
                "end": end,
                "rows": len(frame),
                "missing_sessions": [str(x) for x in missing],
                "unexpected_sessions": [str(x) for x in extra],
            }
        )
        if extra:
            raise ValueError(f"{code}: bars disagree with DCE calendar: {extra}; do not guess")
    return audit
