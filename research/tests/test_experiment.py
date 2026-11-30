"""Synthetic fixtures test engine mechanics only, never reported as market results."""

from datetime import date

import numpy as np
import pandas as pd
import pytest
from lh_experiment.data import research_calendar, validate_bars
from lh_experiment.engine import Assumptions, opening_block, run_variant
from lh_experiment.report import comparison_details, metrics
from lh_experiment.signals import SPOT_COLUMNS, build_signals, load_spot, macd, spot_condition


def spot_frame(rows):
    frame = pd.DataFrame(rows, columns=SPOT_COLUMNS)
    frame["quote_date"] = pd.to_datetime(frame.quote_date)
    frame["published_at"] = pd.to_datetime(frame.published_at, utc=True).dt.tz_convert(
        "Asia/Shanghai"
    )
    return frame


def test_publication_cutoff_and_revisions():
    spot = spot_frame(
        [
            [
                "2025-02-28",
                "2025-02-28T09:00+08:00",
                "河南",
                14,
                "元/公斤",
                "henan_live_hog",
                "same",
            ],
            [
                "2025-03-07",
                "2025-03-07T10:00+08:00",
                "河南",
                15,
                "元/公斤",
                "henan_live_hog",
                "same",
            ],
            [
                "2025-03-07",
                "2025-03-07T15:01+08:00",
                "河南",
                13,
                "元/公斤",
                "henan_live_hog",
                "same",
            ],
        ]
    )
    result = spot_condition(spot, pd.Timestamp("2025-03-07T15:00+08:00"))
    assert result["spot_status"] == "pass"
    assert result["spot_current_price"] == 15
    assert result["spot_previous_price"] == 14
    assert spot_condition(spot, pd.Timestamp("2025-03-07T15:02+08:00"))["spot_status"] == "filtered"


def test_no_future_quote_or_nearest_day_substitution():
    spot = spot_frame(
        [
            [
                "2025-03-01",
                "2025-03-01T09:00+08:00",
                "河南",
                13,
                "元/公斤",
                "henan_live_hog",
                "same",
            ],
            [
                "2025-03-07",
                "2025-03-07T09:00+08:00",
                "河南",
                15,
                "元/公斤",
                "henan_live_hog",
                "same",
            ],
        ]
    )
    result = spot_condition(spot, pd.Timestamp("2025-03-07T15:00+08:00"))
    assert result["spot_status"] == "missing"
    assert result["spot_reason"] == "no_same_series_quote_exactly_7_days_earlier"
    assert spot_condition(spot, pd.Timestamp("2025-02-27T15:00+08:00"))["spot_status"] == "missing"
    assert (
        spot_condition(spot, pd.Timestamp("2025-03-17T15:00+08:00"))["spot_reason"]
        == "latest_quote_older_than_7_days"
    )


@pytest.mark.parametrize(
    "change", ["timezone", "unit", "source", "duplicate", "region", "date", "price"]
)
def test_spot_import_rejects_ambiguous_inputs(tmp_path, change):
    rows = [
        dict(
            zip(
                SPOT_COLUMNS,
                [
                    "2025-03-07",
                    "2025-03-07T10:00+08:00",
                    "河南",
                    "15",
                    "元/公斤",
                    "henan_live_hog",
                    "same",
                ],
                strict=True,
            )
        )
    ]
    if change == "timezone":
        rows[0]["published_at"] = "2025-03-07T10:00"
    elif change == "unit":
        rows[0]["unit"] = "percent"
    elif change == "source":
        rows.append({**rows[0], "quote_date": "2025-02-28", "source": "different"})
    elif change == "duplicate":
        rows.append(rows[0].copy())
    elif change == "region":
        rows[0]["region"] = "四川"
    elif change == "date":
        rows[0]["quote_date"] = "2025-03-08"
    elif change == "price":
        rows[0]["price"] = "0"
    p = tmp_path / "spot.csv"
    pd.DataFrame(rows).to_csv(p, index=False)
    with pytest.raises(ValueError):
        load_spot(p, "henan_live_hog")


def test_macd_causal_and_60_bar_burn_in():
    index = pd.date_range("2024-01-01", periods=160)
    frame = pd.DataFrame({"close": 14000 + np.sin(np.arange(160) / 7) * 1000}, index=index)
    full, prefix = macd(frame), macd(frame.iloc[:100])
    pd.testing.assert_frame_equal(full.iloc[:100], prefix)
    assert not full.cross.iloc[:59].any()
    assert full.cross.iloc[59:].any()


def test_zero_settlement_is_not_replaced_by_close():
    frame = pd.DataFrame(
        [
            dict(
                date="2024-09-25",
                open=14950,
                high=14965,
                low=14835,
                close=14845,
                settlement=0,
                volume=641,
                open_interest=5249,
            )
        ]
    )
    result = validate_bars(frame)
    assert result.iloc[0].close == 14845
    assert pd.isna(result.iloc[0].settlement)


def test_signal_schedule_excludes_delivery_month_and_incomplete_windows():
    bars, cal = synthetic_bars()
    frame = bars["LH2505"]
    frame["close"] = 14000 + np.sin(np.arange(len(frame)) / 7) * 1000
    result = build_signals(bars, cal, date(2025, 1, 2), date(2025, 5, 27), pd.DataFrame())
    assert not result.empty
    assert (
        result.loc[result.eligibility.eq("eligible"), "planned_exit_date"]
        .lt(pd.Timestamp("2025-05-01"))
        .all()
    )
    for row in result.loc[result.eligibility.eq("eligible")].itertuples():
        dates = cal.trading_days(row.signal_date.date(), row.planned_exit_date.date())
        assert row.planned_entry_date.date() == dates[1]
        assert len(dates) == 12  # signal + entry(day 0) + 10 further sessions


def synthetic_bars():
    cal, _ = research_calendar()
    days = pd.DatetimeIndex(cal.trading_days(date(2024, 5, 29), date(2025, 5, 27)))
    frame = pd.DataFrame(
        {
            "open": 13000.0,
            "high": 13100.0,
            "low": 12900.0,
            "close": 13010.0,
            "settlement": 13005.0,
            "volume": 500,
            "open_interest": 5000,
        },
        index=days,
    )
    frame.loc[pd.Timestamp("2025-02-11"), ["open", "high", "low", "close", "settlement"]] = [
        13200,
        13300,
        13100,
        13210,
        13205,
    ]
    return {"LH2505": frame}, cal


def engine_signal(day="2025-01-17", status="pass"):
    return dict(
        signal_id=f"LH2505_{day}",
        contract="LH2505",
        signal_date=pd.Timestamp(day),
        planned_entry_date=pd.Timestamp("2025-01-20"),
        planned_exit_date=pd.Timestamp("2025-02-11"),
        eligibility="eligible",
        spot_status=status,
    )


def test_actual_rqalpha_next_open_ten_sessions_fees_and_daily_reconciliation():
    bars, cal = synthetic_bars()
    a = run_variant(
        bars,
        cal,
        pd.DataFrame([engine_signal()]),
        date(2025, 1, 2),
        date(2025, 2, 14),
        Assumptions(),
        "A",
    )
    trades, fills, orders, equity = a
    trade = trades.iloc[0]
    assert trade.entry_date == pd.Timestamp("2025-01-20")
    # Jan 28-Feb 4 are closed. Entry day counts zero, +10 is Feb 11.
    assert trade.exit_date == pd.Timestamp("2025-02-11")
    assert trade.entry_price == 13005
    assert trade.exit_price == 13195
    assert trade.net_pnl == pytest.approx(2956.16)
    assert len(fills) == len(orders) == 2
    assert equity.iloc[-1].equity == pytest.approx(1_002_956.16)
    np.testing.assert_allclose(equity.equity, equity.engine_total_value, atol=1e-6)


def test_b_filters_only_entry_same_execution_and_overlap_supported():
    bars, cal = synthetic_bars()
    signals = pd.DataFrame([engine_signal(status="filtered"), engine_signal("2025-01-21", "pass")])
    a = run_variant(bars, cal, signals, date(2025, 1, 2), date(2025, 2, 20), Assumptions(), "A")
    b = run_variant(bars, cal, signals, date(2025, 1, 2), date(2025, 2, 20), Assumptions(), "B")
    assert len(a[0]) == 2 and len(b[0]) == 1
    assert a[3].open_lots.max() == 2
    common = a[0].loc[a[0].signal_id.eq(b[0].iloc[0].signal_id)].iloc[0]
    for field in ["entry_date", "entry_price", "exit_date", "exit_price", "net_pnl"]:
        assert common[field] == b[0].iloc[0][field]


def test_rejected_entry_is_recorded_not_carried_to_next_day():
    bars, cal = synthetic_bars()
    bars["LH2505"].loc[pd.Timestamp("2025-01-20"), "volume"] = 0
    trades, fills, orders, equity = run_variant(
        bars,
        cal,
        pd.DataFrame([engine_signal()]),
        date(2025, 1, 2),
        date(2025, 2, 14),
        Assumptions(),
        "A",
    )
    assert fills.empty
    assert trades.iloc[0].status == "entry_unfilled"
    assert orders.iloc[0].reason == "zero_daily_volume_no_trades"
    assert equity.nav.eq(1).all()


def test_single_price_and_missing_bar_blocks():
    bars, _ = synthetic_bars()
    day = pd.Timestamp("2025-01-20")
    bars["LH2505"].loc[day, ["open", "high", "low", "close"]] = 13000
    assert opening_block(bars, "LH2505", day) == "single_price_day_cannot_verify_open_liquidity"
    assert opening_block(bars, "LH2505", pd.Timestamp("2025-01-28")) == "missing_bar"


def test_exit_failure_retries_next_session():
    bars, cal = synthetic_bars()
    bars["LH2505"].loc[pd.Timestamp("2025-02-11"), "volume"] = 0
    trades, _, orders, _ = run_variant(
        bars,
        cal,
        pd.DataFrame([engine_signal()]),
        date(2025, 1, 2),
        date(2025, 2, 14),
        Assumptions(),
        "A",
    )
    assert trades.iloc[0].exit_date == pd.Timestamp("2025-02-12")
    assert len(orders) == 3
    assert orders.iloc[1].reason == "zero_daily_volume_no_trades"


def test_margin_rejection_is_recorded():
    bars, cal = synthetic_bars()
    trades, fills, orders, _ = run_variant(
        bars,
        cal,
        pd.DataFrame([engine_signal()]),
        date(2025, 1, 2),
        date(2025, 2, 14),
        Assumptions(capital=1000),
        "A",
    )
    assert trades.iloc[0].status == "entry_unfilled"
    assert fills.empty
    assert orders.iloc[0].status != "submitted"


def test_missing_data_not_counted_as_avoided_losses():
    signals = pd.DataFrame(
        [
            dict(signal_id=str(i), eligibility="eligible", spot_status=s)
            for i, s in enumerate(["filtered", "filtered", "missing", "filtered"])
        ]
    )
    a = pd.DataFrame(
        [
            dict(signal_id=str(i), status=s, net_pnl=p)
            for i, (s, p) in enumerate(
                [("closed", -100), ("closed", 50), ("closed", -1000), ("entry_unfilled", np.nan)]
            )
        ]
    )
    _, _, missing, totals = comparison_details(signals, a)
    assert totals["avoided_losses_cny"] == 100
    assert totals["missed_profits_cny"] == 50
    assert totals["net_filter_benefit_cny"] == 50
    assert len(missing) == 1


def test_metrics_includes_initial_loss_and_idle_days():
    equity = pd.DataFrame({"equity": [900.0, 900.0, 990.0], "open_lots": [0, 0, 0]})
    result = metrics(pd.DataFrame(), equity, 1000, "A", "completed")
    assert result["max_drawdown"] == pytest.approx(0.1)
    assert result["account_return"] == pytest.approx(-0.01)
    assert result["annual_sharpe_252_rf0"] == pytest.approx(0, abs=1e-12)
    pending = metrics(pd.DataFrame(), pd.DataFrame(), 1000, "B", "pending_spot_data")
    assert pending["closed_trades"] is None
    assert pending["account_return"] is None
