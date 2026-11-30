from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from rqalpha import run_func
from rqalpha.api import buy_open, sell_close, update_universe
from rqalpha.const import EXECUTION_PHASE
from rqalpha.core.events import EVENT
from rqalpha.core.execution_context import ExecutionContext
from rqalpha.environment import Environment

from . import rq_source
from .rq_source import LocalDailySource


@dataclass(frozen=True)
class Assumptions:
    capital: float = 1_000_000
    fee_rate: float = 0.0002
    slippage_ticks: float = 1
    margin_rate: float = 0.20
    hold_sessions: int = 10


def opening_block(bars, code, day):
    frame = bars[code]
    if day not in frame.index:
        return "missing_bar"
    row = frame.loc[day]
    if row.volume == 0:
        return "zero_daily_volume_no_trades"
    if row.high == row.low:
        return "single_price_day_cannot_verify_open_liquidity"
    if not np.isfinite(row.open) or row.open <= 0:
        return "invalid_open"
    return None


def run_variant(bars, calendar, signals, start, end, assumptions, variant):
    """Submit actual engine orders and retain every fill/reject against its signal."""
    sessions = pd.DatetimeIndex(calendar.trading_days(start, end))
    lots, fills, attempts, equity, pending = {}, [], [], [], []
    order_links = {}
    current_link = [None]
    last_rejection = [None]
    by_day = {day: group.to_dict("records") for day, group in signals.groupby("signal_date")}
    rq_source.ACTIVE_SOURCE = LocalDailySource(
        bars, calendar, assumptions.fee_rate, assumptions.margin_rate
    )

    def on_trade(event):
        if ExecutionContext.phase() != EXECUTION_PHASE.OPEN_AUCTION:
            raise RuntimeError("Unexpected non-opening fill; close-price execution is forbidden")
        trade = event.trade
        link = order_links.get(trade.order_id, current_link[0])
        if link is None:
            raise RuntimeError(f"Unexpected engine fill (e.g. liquidation): {trade}")
        sid, action = link
        order_links[trade.order_id] = link
        row = {
            "signal_id": sid,
            "action": action,
            "contract": trade.order_book_id,
            "date": pd.Timestamp(event.trade.trading_datetime).normalize(),
            "engine_time": str(trade.trading_datetime),
            "price": trade.last_price,
            "quantity": trade.last_quantity,
            "commission": trade.commission,
            "transaction_cost": trade.transaction_cost,
            "order_id": trade.order_id,
            "trade_id": trade.exec_id,
            "variant": variant,
        }
        fills.append(row)
        lot = lots[sid]
        expected_price = bars[lot["contract"]].at[row["date"], "open"] + (
            5 * assumptions.slippage_ticks * (1 if action == "entry" else -1)
        )
        np.testing.assert_allclose(row["price"], expected_price, rtol=0, atol=1e-8)
        np.testing.assert_allclose(
            row["transaction_cost"], row["price"] * 16 * assumptions.fee_rate, rtol=0, atol=1e-8
        )
        if action == "entry":
            lot.update(
                entry_date=row["date"],
                entry_price=row["price"],
                entry_fee=row["transaction_cost"],
                status="open",
            )
            idx = sessions.get_loc(row["date"])
            lot["exit_due"] = sessions[idx + assumptions.hold_sessions]
        else:
            lot.update(
                exit_date=row["date"],
                exit_price=row["price"],
                exit_fee=row["transaction_cost"],
                status="closed",
            )
            lot["gross_pnl"] = (lot["exit_price"] - lot["entry_price"]) * 16
            lot["net_pnl"] = lot["gross_pnl"] - lot["entry_fee"] - lot["exit_fee"]

    def submit(sid, action, day):
        lot = lots[sid]
        block = opening_block(bars, lot["contract"], day)
        record = {
            "variant": variant,
            "signal_id": sid,
            "date": day,
            "contract": lot["contract"],
            "action": action,
            "status": "blocked" if block else "submitted",
            "reason": block or "",
        }
        attempts.append(record)
        if block:
            if action == "entry":
                lot.update(status="entry_unfilled", entry_failure=block)
            return
        # Auction matching may be synchronous; on_trade uses current_link until
        # the order object is returned by the API.
        func = buy_open if action == "entry" else sell_close
        current_link[0] = (sid, action)
        last_rejection[0] = None
        try:
            order = func(lot["contract"], 1)
        finally:
            current_link[0] = None
        if isinstance(order, list):
            if len(order) > 1:
                raise RuntimeError("Unexpected multiple orders for a single lot")
            order = order[0] if order else None
        if order is None:
            record.update(
                status="rejected", reason=last_rejection[0] or "frontend_rejection_no_reason"
            )
            if action == "entry":
                lot.update(status="entry_unfilled", entry_failure=record["reason"])
            return
        order_links[order.order_id] = (sid, action)
        pending.append((order, record))

    def settle_pending():
        for order, record in pending:
            record.update(
                status=str(order.status),
                reason=order.message,
                filled_quantity=order.filled_quantity,
                order_id=order.order_id,
            )
            if order.filled_quantity == 0 and record["action"] == "entry":
                lots[record["signal_id"]].update(
                    status="entry_unfilled", entry_failure=order.message
                )
        pending.clear()

    def init(context):
        update_universe(sorted(bars))
        env = Environment.get_instance()
        env.event_bus.add_listener(EVENT.TRADE, on_trade)
        env.event_bus.add_listener(EVENT.ORDER_CREATION_REJECT, record_rejection)
        env.event_bus.add_listener(EVENT.POST_SETTLEMENT, record_equity)

    def record_rejection(event):
        last_rejection[0] = event.reason

    def record_equity(event):
        env = Environment.get_instance()
        day = pd.Timestamp(env.trading_dt).normalize()
        # Reconstruct settlement-marked equity from actual engine fills, not
        # from a synthetic stream of percentage returns on futures prices.
        realised = sum(x["net_pnl"] for x in lots.values() if x["status"] == "closed")
        unrealised = 0.0
        for lot in lots.values():
            if lot["status"] != "open":
                continue
            if day not in bars[lot["contract"]].index:
                raise ValueError(
                    f"Cannot mark open lot with missing settlement: {day} {lot['contract']}"
                )
            settle = bars[lot["contract"]].at[day, "settlement"]
            if not np.isfinite(settle):
                raise ValueError("Missing settlement for held position; no stale-price fill")
            unrealised += (settle - lot["entry_price"]) * 16 - lot["entry_fee"]
        value = assumptions.capital + realised + unrealised
        # Engine cash is checked against the independent settlement ledger.
        account = env.portfolio.accounts[next(iter(env.portfolio.accounts))]
        engine_settled_value = account.total_value
        equity.append(
            {
                "date": day,
                "variant": variant,
                "equity": value,
                "nav": value / assumptions.capital,
                "engine_total_value": engine_settled_value,
                "open_lots": sum(x["status"] == "open" for x in lots.values()),
            }
        )

    def open_auction(context, bar_dict):
        day = pd.Timestamp(context.now).normalize()
        # Exit before entry so both variants use the same capital availability convention.
        for sid, lot in list(lots.items()):
            if lot["status"] == "open" and lot["exit_due"] <= day:
                submit(sid, "exit", day)
        for signal in (
            by_day.get(sessions[sessions.get_loc(day) - 1], []) if day != sessions[0] else []
        ):
            sid = signal["signal_id"]
            if signal["eligibility"] != "eligible":
                continue
            if variant == "B" and signal["spot_status"] != "pass":
                continue
            lots[sid] = {
                "signal_id": sid,
                "contract": signal["contract"],
                "signal_date": signal["signal_date"],
                "planned_entry_date": signal["planned_entry_date"],
                "planned_exit_date": signal["planned_exit_date"],
                "status": "entry_pending",
                "variant": variant,
            }
            submit(sid, "entry", day)

    def handle_bar(context, bar_dict):
        settle_pending()

    config = {
        "base": {
            "start_date": str(start),
            "end_date": str(end),
            "frequency": "1d",
            "accounts": {"future": assumptions.capital},
            "rqdatac_uri": "disabled",
            "auto_update_bundle": False,
            "capital_gain_tax_rate": 0,
        },
        "extra": {"log_level": "warning"},
        "mod": {
            "lh_local": {"enabled": True, "lib": "lh_experiment.rq_source", "priority": 1000},
            "sys_simulation": {
                "enabled": True,
                "matching_type": "current_bar",
                "volume_limit": False,
                "price_limit": False,
                "inactive_limit": False,
                "slippage_model": "TickSizeSlippage",
                "slippage": assumptions.slippage_ticks,
            },
            "sys_accounts": {"enabled": True, "futures_settlement_price_type": "settlement"},
            "sys_transaction_cost": {"enabled": True, "commission_multiplier": 1},
            "sys_analyser": {"enabled": False},
            "sys_progress": {"enabled": False},
        },
    }
    # Our strategy submits exclusively in open_auction, where RQAlpha explicitly
    # uses the day's actual opening price, independent of close matching config.
    run_func(config=config, init=init, open_auction=open_auction, handle_bar=handle_bar)
    if len(equity) != len(sessions):
        raise RuntimeError(
            f"Incomplete RQAlpha execution: {len(equity)}/{len(sessions)} days; see log"
        )
    trades = pd.DataFrame(lots.values())
    fills_frame, attempts_frame, equity_frame = (
        pd.DataFrame(fills),
        pd.DataFrame(attempts),
        pd.DataFrame(equity),
    )
    if not fills_frame.empty and not fills_frame.quantity.eq(1).all():
        raise AssertionError("Each signal must trade exactly one lot")
    # Daily reconciliation also covers overlapping lots in the same contract.
    np.testing.assert_allclose(
        equity_frame.equity, equity_frame.engine_total_value, rtol=0, atol=1e-6
    )
    return trades, fills_frame, attempts_frame, equity_frame
