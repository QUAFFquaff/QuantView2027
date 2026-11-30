from __future__ import annotations

import numpy as np
import pandas as pd
from rqalpha.const import COMMISSION_TYPE, INSTRUMENT_TYPE, TRADING_CALENDAR_TYPE
from rqalpha.data.base_data_source.storages import FuturesTradingParameters
from rqalpha.interface import AbstractDataSource, AbstractMod
from rqalpha.mod.rqalpha_mod_sys_simulation.matcher.bar_matcher import DefaultBarMatcher
from rqalpha.model.instrument import Instrument

ACTIVE_SOURCE = None


class LocalDailySource(AbstractDataSource):
    """Small explicit LH-only adapter. No bundle, login, or online engine queries."""

    def __init__(self, bars, calendar, fee_rate=0.0002, margin_rate=0.20):
        self.frames, self.records, self.instruments = bars, {}, {}
        self.calendar = pd.DatetimeIndex(
            sorted(day for day, opened in calendar.days.items() if opened)
        )
        self.fee_rate, self.margin_rate = fee_rate, margin_rate
        for code, original in bars.items():
            frame = original.copy()
            frame["datetime"] = frame.index.strftime("%Y%m%d").astype("int64") * 1000000
            frame["prev_settlement"] = frame.settlement.shift()
            frame["total_turnover"] = np.nan  # not provided; no fabricated VWAP
            frame["limit_up"], frame["limit_down"] = np.nan, np.nan
            self.records[code] = frame.to_records(index=False)
            delivery = pd.Timestamp(year=2000 + int(code[2:4]), month=int(code[4:]), day=1)
            month_days = self.calendar[
                (self.calendar.year == delivery.year) & (self.calendar.month == delivery.month)
            ]
            # Contract rule: fourth-last trading day of delivery month; research
            # eligibility is stricter and excludes holding into that month.
            maturity = month_days[-4]
            self.instruments[code] = Instrument(
                {
                    "order_book_id": code,
                    "symbol": code,
                    "type": "Future",
                    "exchange": "DCE",
                    "underlying_symbol": "LH",
                    "round_lot": 1,
                    "contract_multiplier": 16,
                    "listed_date": str(frame.index.min().date()),
                    "de_listed_date": str(maturity.date()),
                    "maturity_date": str(maturity.date()),
                    "margin_rate": margin_rate,
                    "trading_hours": "09:01-10:15,10:31-11:30,13:31-15:00",
                },
                futures_tick_size_getter=lambda _: 5,
            )

    def get_instruments(self, id_or_syms=None, types=None):
        return [
            ins
            for code, ins in self.instruments.items()
            if (id_or_syms is None or code in id_or_syms) and (types is None or ins.type in types)
        ]

    def get_trading_calendars(self):
        return {TRADING_CALENDAR_TYPE.EXCHANGE: self.calendar}

    def available_data_range(self, frequency):
        return self.calendar[0].date(), self.calendar[-1].date()

    def get_bar(self, instrument, dt, frequency):
        if frequency != "1d":
            raise NotImplementedError("Daily only")
        frame = self.frames[instrument.order_book_id]
        day = pd.Timestamp(dt).normalize()
        if day not in frame.index:
            return None
        idx = frame.index.get_loc(day)
        return dict(
            zip(
                self.records[instrument.order_book_id].dtype.names,
                self.records[instrument.order_book_id][idx],
                strict=True,
            )
        )

    def get_open_auction_bar(self, instrument, dt):
        row = self.get_bar(instrument, dt, "1d")
        if row is None:
            return dict.fromkeys(
                ["datetime", "open", "last", "limit_up", "limit_down", "volume", "total_turnover"],
                np.nan,
            )
        # Auction volume is unavailable; never substitute full-day volume.
        return {
            "datetime": row["datetime"],
            "open": row["open"],
            "last": row["open"],
            "limit_up": np.nan,
            "limit_down": np.nan,
            "volume": np.nan,
            "total_turnover": np.nan,
        }

    def get_open_auction_volume(self, instrument, dt):
        return np.nan

    def get_settle_price(self, instrument, date):
        row = self.get_bar(instrument, date, "1d")
        if row is None or not np.isfinite(row["settlement"]):
            raise ValueError(f"Missing real settlement: {instrument.order_book_id} {date}")
        return row["settlement"]

    def history_bars(self, instrument, bar_count, frequency, fields, dt, **kwargs):
        # Mirrors RQAlpha's daily source API: dt is an inclusive upper bound.
        rows = self.records[instrument.order_book_id]
        cutoff = int(pd.Timestamp(dt).strftime("%Y%m%d")) * 1000000
        rows = rows[rows["datetime"] <= cutoff]
        if bar_count is not None:
            rows = rows[-bar_count:]
        return rows if fields is None else rows[fields]

    def get_futures_trading_parameters(self, instrument, dt):
        return FuturesTradingParameters(
            self.fee_rate,
            self.fee_rate,
            COMMISSION_TYPE.BY_MONEY,
            self.fee_rate,
            self.margin_rate,
            self.margin_rate,
        )

    def get_yield_curve(self, start_date, end_date, tenor=None):
        return None  # Report uses an explicitly zero risk-free rate.

    def is_suspended(self, order_book_id, dates):
        return [False] * len(dates)


class OpeningMatcher(DefaultBarMatcher):
    """RQAlpha 6.5 skips auction slippage; apply the declared tick cost here."""

    def _get_execution_price(self, order, deal_price, open_auction):
        return self._slippage_decider.get_trade_price(order, deal_price)


class LocalResearchMod(AbstractMod):
    def start_up(self, env, mod_config):
        if ACTIVE_SOURCE is None:
            raise RuntimeError("Research source not configured")
        env.set_data_source(ACTIVE_SOURCE)
        env.broker.register_matcher(
            INSTRUMENT_TYPE.FUTURE, OpeningMatcher(env, env.config.mod.sys_simulation)
        )

    def tear_down(self, code, exception=None):
        pass


def load_mod():
    return LocalResearchMod()
