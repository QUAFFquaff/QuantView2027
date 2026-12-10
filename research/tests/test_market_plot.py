import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from plot_lh import choose_contract, prepare_selected, read_quotes, summarize_series  # noqa: E402


def test_intraday_new_low_does_not_imply_closing_new_low():
    data = pd.DataFrame({"trade_date": pd.to_datetime(["2026-12-07", "2026-12-08"]),
                         "close": [9035.0, 9055.0], "low": [9030.0, 8940.0]})
    result = summarize_series(data, "LH0", "test")
    assert result["new_intraday_low"] is True
    assert result["new_closing_low"] is False
    assert result["min_close_date"] == "2026-12-07"
    assert result["min_low_date"] == "2026-12-08"


def test_tied_low_is_not_a_strict_new_low_and_future_bars_are_excluded():
    data = pd.DataFrame({"trade_date": pd.to_datetime(["2026-12-07", "2026-12-08", "2026-12-09"]),
                         "close": [100.0, 100.0, 50.0], "low": [90.0, 90.0, 40.0]})
    result = summarize_series(data, "LH0", "test", as_of="2026-12-08")
    assert result["closing_sample_record"] is True
    assert result["intraday_sample_record"] is True
    assert result["new_closing_low"] is False
    assert result["new_intraday_low"] is False
    assert result["sample_rows"] == 2


def test_chart_window_does_not_change_record_low_or_ma_warmup():
    data = pd.DataFrame({"contract_code": ["LH2703"] * 80,
                         "trade_date": pd.date_range("2026-01-01", periods=80),
                         "close": [50.0] + [100.0] * 79, "low": [45.0] + [90.0] * 79})
    full, window = prepare_selected(data, "LH2703", 5)
    assert len(window) == 5
    assert window.ma60.notna().all()
    result = summarize_series(full, "LH2703", "test")
    assert result["min_low"] == 45.0
    assert result["sample_rows"] == 80


def test_latest_main_selection_excludes_stale_contract():
    data = pd.DataFrame({"contract_code": ["LH2611", "LH2701", "LH2703"],
                         "trade_date": pd.to_datetime(["2026-11-13", "2026-12-08", "2026-12-08"]),
                         "open_interest": [999999, 100, 100], "volume": [999999, 100, 200]})
    assert choose_contract(data) == "LH2703"
    with pytest.raises(ValueError, match="no bar"):
        choose_contract(data, "LH2611")


@pytest.mark.parametrize("invalid", ["duplicate", "ohlc"])
def test_invalid_quote_files_are_rejected(tmp_path, invalid):
    row = dict(trade_date="2026-12-08", contract_code="LH2703", open=100, high=110,
               low=90, close=105, volume=10, open_interest=20)
    data = pd.DataFrame([row, row] if invalid == "duplicate" else [{**row, "high": 95}])
    path = tmp_path / "quotes.csv"
    data.to_csv(path, index=False)
    with pytest.raises(ValueError):
        read_quotes(path)
