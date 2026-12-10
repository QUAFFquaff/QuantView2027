"""From repo root: conda run -n research python research/run_lh.py --fetch."""

# ruff: noqa: E402 -- set repo source path and local matplotlib cache before imports
from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
import subprocess
import sys
from dataclasses import asdict
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("MPLCONFIGDIR", str(ROOT / "research/data/matplotlib_cache"))

import pandas as pd
from lh_experiment.data import (
    RESEARCH,
    audit_calendar,
    load_contract,
    research_calendar,
    sha256,
    write_json,
)
from lh_experiment.engine import Assumptions, run_variant
from lh_experiment.report import export_cohort
from lh_experiment.signals import build_signals, load_spot


def main():
    parser = argparse.ArgumentParser(
        description="Local RQAlpha LH MACD vs point-in-time Henan spot filter"
    )
    parser.add_argument(
        "--fetch", action="store_true", help="Explicitly allow missing public data download"
    )
    parser.add_argument("--contracts", default="LH2503,LH2505,LH2507,LH2509,LH2511")
    parser.add_argument("--start", type=date.fromisoformat, default=date(2025, 1, 2))
    parser.add_argument("--end", type=date.fromisoformat, default=date(2025, 10, 31))
    parser.add_argument("--spot-csv", type=Path)
    parser.add_argument("--spot-series", default="henan_live_hog")
    parser.add_argument("--capital", type=float, default=1_000_000)
    parser.add_argument("--fee-rate", type=float, default=0.0002)
    parser.add_argument("--slippage-ticks", type=float, default=1)
    parser.add_argument("--margin-rate", type=float, default=0.20)
    parser.add_argument(
        "--output", type=Path, help="New result directory; existing directories refused"
    )
    args = parser.parse_args()
    if not (
        args.capital > 0
        and 0 <= args.fee_rate < 0.1
        and args.slippage_ticks >= 0
        and 0 < args.margin_rate <= 1
    ):
        parser.error("Invalid capital/fee/slippage/margin")
    if args.start > args.end:
        parser.error("start must precede end")
    contracts = sorted(set(x.strip().upper() for x in args.contracts.split(",") if x.strip()))
    if not contracts:
        parser.error("contracts cannot be empty")
    calendar, calendar_meta = research_calendar()
    calendar.trading_days(args.start, args.end)  # fail unknown years before any run
    bars, sources, failures = {}, {}, {}
    for code in sorted(set(contracts) | {"LH2505"}):
        try:
            bars[code], sources[code] = load_contract(
                code, RESEARCH / "data/futures", fetch=args.fetch
            )
            print(
                f"{code}: {len(bars[code])} bars, {bars[code].index.min().date()} .. {bars[code].index.max().date()}",
                flush=True,
            )
        except Exception as exc:
            failures[code] = f"{type(exc).__name__}: {exc}"
            print(f"{code}: UNAVAILABLE {failures[code]}", flush=True)
    if "LH2505" not in bars:
        raise RuntimeError("LH2505 verification blocked: " + failures["LH2505"])
    day = pd.Timestamp("2025-03-07")
    actual = bars["LH2505"].loc[day, ["open", "close", "settlement"]].to_dict()
    expected = {"open": 13100, "close": 13145, "settlement": 13125}
    probe = {
        "contract": "LH2505",
        "date": str(day.date()),
        "actual": actual,
        "expected": expected,
        "matches": actual == expected,
        "source": sources["LH2505"],
    }
    print(
        "REAL BAR CHECK: " + json.dumps(probe["actual"]),
        "match=" + str(probe["matches"]),
        flush=True,
    )
    audit = audit_calendar(bars, calendar)
    spot = load_spot(args.spot_csv, args.spot_series)
    assumptions = Assumptions(args.capital, args.fee_rate, args.slippage_ticks, args.margin_rate)
    instant = datetime.now(ZoneInfo("Asia/Shanghai"))
    output = (args.output or RESEARCH / "results" / instant.strftime("%Y%m%d_%H%M%S_%f")).resolve()
    output.mkdir(parents=True, exist_ok=False)
    write_json(output / "bar_check.json", probe)
    write_json(output / "calendar_audit.json", audit)
    pd.DataFrame(
        {
            "trade_date": sorted(calendar.days),
            "is_trading_day": [calendar.days[d] for d in sorted(calendar.days)],
        }
    ).to_csv(output / "calendar.csv", index=False)
    git = subprocess.run(
        ["git", "-c", f"safe.directory={ROOT.as_posix()}", "rev-parse", "HEAD"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    source_hashes = {
        str(p.relative_to(ROOT)): sha256(p.read_bytes())
        for p in sorted((RESEARCH / "lh_experiment").glob("*.py"))
    }
    for relative in (
        "research/run_lh.py",
        "research/calendar_holidays.json",
        "research/requirements.lock.txt",
        "research/environment.yml",
    ):
        source_hashes[relative] = sha256((ROOT / relative).read_bytes())
    provenance = {
        "created_at": instant.isoformat(),
        "engine": "RQAlpha",
        "git_head": git.stdout.strip(),
        "local_uncommitted_code_sha256": source_hashes,
        "assumptions": asdict(assumptions),
        "requested_start": args.start,
        "requested_end": args.end,
        "requested_contracts": contracts,
        "unavailable_contracts": failures,
        "sources": sources,
        "calendar": calendar_meta,
        "spot_csv": str(args.spot_csv) if args.spot_csv else None,
        "spot_csv_sha256": sha256(args.spot_csv.read_bytes()) if args.spot_csv else None,
        "spot_series": args.spot_series,
        "python": sys.version,
        "python_executable": sys.executable,
        "environment_prefix": sys.prefix,
        "environment_manager": "conda" if (Path(sys.prefix) / "conda-meta").is_dir() else "venv",
        "calendar_notice_backups": {
            p.name: sha256(p.read_bytes())
            for p in (RESEARCH / "data/calendar").glob("*_notice.html")
        },
        "packages": {
            name: importlib.metadata.version(name)
            for name in ["rqalpha", "pandas", "numpy", "duckdb", "plotly", "matplotlib"]
        },
    }
    (output / "environment.freeze.txt").write_text(
        subprocess.check_output([sys.executable, "-m", "pip", "freeze"], text=True),
        encoding="utf-8",
    )
    for code, frame in bars.items():
        frame.to_csv(output / f"input_{code}.csv", encoding="utf-8-sig")
    summaries = []
    cohorts = {"single_LH2505": {"LH2505": bars["LH2505"]}}
    available = {code: bars[code] for code in contracts if code in bars}
    if len(available) > 1:
        cohorts["multi_LH_2025"] = available
    for name, sample in cohorts.items():
        signals = build_signals(
            sample, calendar, args.start, args.end, spot, assumptions.hold_sessions
        )
        if signals.empty:
            raise ValueError(f"{name}: no MACD signals in requested interval")
        print(f"Running {name}: {len(signals)} MACD signals", flush=True)
        a = run_variant(sample, calendar, signals, args.start, args.end, assumptions, "A")
        eligible = signals.loc[signals.eligibility.eq("eligible")]
        b_status = (
            "pending_spot_data"
            if eligible.empty or eligible.spot_status.eq("missing").all()
            else (
                "partial_spot_coverage" if eligible.spot_status.eq("missing").any() else "completed"
            )
        )
        if b_status == "pending_spot_data":
            b = tuple(pd.DataFrame() for _ in range(4))
        else:
            b = run_variant(sample, calendar, signals, args.start, args.end, assumptions, "B")
        cohort_meta = {
            **provenance,
            "cohort": name,
            "contracts": list(sample),
            "b_status": b_status,
            "calendar_audit": [x for x in audit if x["contract"] in sample],
            "data_quality": [
                {
                    "contract": code,
                    "date": str(day.date()),
                    "issue": "missing_real_settlement_kept_for_close_only_warmup",
                }
                for code, frame in sample.items()
                for day in frame.index[frame.settlement.isna()]
            ],
            "sample_scope": "process_validation_only"
            if len(sample) == 1
            else "five_2025_delivery_contracts_no_parameter_search",
        }
        result = export_cohort(output / name, signals, a, b, assumptions, b_status, cohort_meta)
        result.insert(0, "cohort", name)
        summaries.append(result)
        print(result.to_string(index=False), flush=True)
    pd.concat(summaries).to_csv(output / "summary.csv", index=False, encoding="utf-8-sig")
    write_json(output / "manifest.json", provenance)
    links = "".join(f'<li><a href="{name}/report.html">{name}</a></li>' for name in cohorts)
    (output / "index.html").write_text(
        f'<meta charset="utf-8"><h1>本地 LH 回测实验</h1><ul>{links}</ul><p>B 缺报价时绩效留空。先读各实验口径与限制。</p>',
        encoding="utf-8",
    )
    write_json(
        RESEARCH / "results/latest.json",
        {"path": str(output), "report": str(output / "index.html")},
    )
    print(f"RESULTS: {output}\nOPEN: {output / 'index.html'}", flush=True)


if __name__ == "__main__":
    main()
