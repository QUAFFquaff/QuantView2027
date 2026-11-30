from __future__ import annotations

import html
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import plotly.graph_objects as go

from .data import write_json

METRIC_COLUMNS = [
    "variant",
    "status",
    "closed_trades",
    "open_lots",
    "entry_unfilled",
    "mean_net_pnl_per_lot_cny",
    "total_net_pnl_cny",
    "account_return",
    "annualized_return_252",
    "max_drawdown",
    "annual_sharpe_252_rf0",
]


def metrics(trades, equity, capital, variant, status):
    if equity.empty:
        return dict.fromkeys(METRIC_COLUMNS) | {"variant": variant, "status": status}
    closed = trades.loc[trades.status.eq("closed")] if not trades.empty else pd.DataFrame()
    values = np.r_[capital, equity.equity.to_numpy()]
    returns = values[1:] / values[:-1] - 1
    deviation = returns.std(ddof=1) if len(returns) > 1 else np.nan
    return {
        "variant": variant,
        "status": status,
        "closed_trades": len(closed),
        "open_lots": int(equity.iloc[-1].open_lots),
        "entry_unfilled": int(trades.status.eq("entry_unfilled").sum()) if not trades.empty else 0,
        "mean_net_pnl_per_lot_cny": float(closed.net_pnl.mean()) if len(closed) else None,
        "total_net_pnl_cny": float(values[-1] - capital),
        "account_return": values[-1] / capital - 1,
        "annualized_return_252": (values[-1] / capital) ** (252 / len(returns)) - 1,
        "max_drawdown": float((1 - values / np.maximum.accumulate(values)).max()),
        "annual_sharpe_252_rf0": float(returns.mean() / deviation * np.sqrt(252))
        if deviation > 0
        else None,
    }


def csv(path, frame, columns=()):
    if frame.empty and len(frame.columns) == 0:
        frame = pd.DataFrame(columns=list(columns))
    frame.to_csv(path, index=False, encoding="utf-8-sig", float_format="%.10f")


def comparison_details(signals, a_trades):
    joined = signals.copy()
    fields = [
        "signal_id",
        "status",
        "entry_date",
        "entry_price",
        "entry_fee",
        "exit_date",
        "exit_price",
        "exit_fee",
        "gross_pnl",
        "net_pnl",
        "entry_failure",
    ]
    detail = a_trades.reindex(columns=fields).rename(
        columns={c: f"A_{c}" for c in fields if c != "signal_id"}
    )
    joined = joined.merge(detail, on="signal_id", how="left", validate="one_to_one")
    filtered = joined.loc[joined.spot_status.eq("filtered")].copy()
    missing = joined.loc[joined.spot_status.eq("missing")].copy()
    eligible = filtered.loc[filtered.eligibility.eq("eligible") & filtered.A_status.eq("closed")]
    pnl = pd.to_numeric(eligible.A_net_pnl)
    sums = {
        "filtered_signals": len(filtered),
        "filtered_eligible_closed_A_trades": len(eligible),
        "avoided_losses_cny": float(-pnl[pnl < 0].sum()),
        "missed_profits_cny": float(pnl[pnl > 0].sum()),
        "net_filter_benefit_cny": float(-pnl.sum()),
        "missing_quote_signals": len(missing),
        "missing_eligible_signals": int(missing.eligibility.eq("eligible").sum()),
        "note": "Only known not-higher spot pairs and completed A trades enter these sums. Missing quotes never count as successful filters.",
    }
    return joined, filtered, missing, sums


def export_cohort(path: Path, signals, a, b, assumptions, b_status, provenance):
    path.mkdir(parents=True, exist_ok=False)
    a_trades, a_fills, a_attempts, a_equity = a
    b_trades, b_fills, b_attempts, b_equity = b
    summaries = pd.DataFrame(
        [
            metrics(a_trades, a_equity, assumptions.capital, "A", "completed"),
            metrics(b_trades, b_equity, assumptions.capital, "B", b_status),
        ]
    )
    all_details, filtered, missing, sums = comparison_details(signals, a_trades)
    write_json(
        path / "filter_totals.json",
        sums
        if b_status != "pending_spot_data"
        else {
            **sums,
            "avoided_losses_cny": None,
            "missed_profits_cny": None,
            "net_filter_benefit_cny": None,
            "note": "B pending spot data; unknown, not zero avoided/missed.",
        },
    )
    for variant, trades, fills, attempts, equity in [("A", *a), ("B", *b)]:
        csv(
            path / f"trades_{variant}.csv",
            trades,
            [
                "signal_id",
                "contract",
                "signal_date",
                "entry_date",
                "entry_price",
                "exit_date",
                "exit_price",
                "net_pnl",
                "status",
            ],
        )
        csv(
            path / f"fills_{variant}.csv",
            fills,
            ["signal_id", "action", "date", "contract", "price", "quantity", "commission"],
        )
        csv(
            path / f"orders_{variant}.csv",
            attempts,
            ["signal_id", "action", "date", "status", "reason"],
        )
        csv(path / f"equity_{variant}.csv", equity, ["date", "equity", "nav", "open_lots"])
    csv(path / "summary.csv", summaries)
    csv(path / "signals.csv", all_details)
    csv(path / "filtered_signals.csv", filtered)
    csv(path / "missing_spot_signals.csv", missing)
    csv(path / "ineligible_signals.csv", all_details.loc[all_details.eligibility.ne("eligible")])
    coverage = []
    for code in provenance["contracts"]:
        source_audit = next(x for x in provenance["calendar_audit"] if x["contract"] == code)
        selected = (
            a_trades.loc[a_trades.contract.eq(code)] if not a_trades.empty else pd.DataFrame()
        )
        closed = selected.loc[selected.status.eq("closed")] if not selected.empty else selected
        coverage.append(
            {
                "contract": code,
                "raw_first_date": source_audit["start"],
                "raw_last_date": source_audit["end"],
                "raw_rows": source_audit["rows"],
                "test_start": provenance["requested_start"],
                "test_end": provenance["requested_end"],
                "A_closed_trades": len(closed),
                "A_first_entry": closed.entry_date.min() if len(closed) else None,
                "A_last_exit": closed.exit_date.max() if len(closed) else None,
                "A_total_net_pnl_cny": closed.net_pnl.sum() if len(closed) else None,
                "missing_raw_sessions": ",".join(source_audit["missing_sessions"]),
            }
        )
    coverage = pd.DataFrame(coverage)
    csv(path / "sample_coverage.csv", coverage)
    human_summary = []
    for row in summaries.to_dict("records"):
        pending = row["status"] == "pending_spot_data"
        human_summary.append(
            {
                "版本": row["variant"],
                "状态": "待补河南报价"
                if pending
                else (
                    "部分报价，缺失信号单列" if row["status"] == "partial_spot_coverage" else "完成"
                ),
                "往返交易次数": "—" if pending else f"{row['closed_trades']:.0f}",
                "每手平均净盈亏(元)": "—"
                if pd.isna(row["mean_net_pnl_per_lot_cny"])
                else f"{row['mean_net_pnl_per_lot_cny']:,.2f}",
                "账户净盈亏(元)": "—" if pending else f"{row['total_net_pnl_cny']:,.2f}",
                "账户收益率": "—" if pending else f"{row['account_return']:.2%}",
                "最大回撤": "—" if pending else f"{row['max_drawdown']:.2%}",
                "年化夏普": "—"
                if pd.isna(row["annual_sharpe_252_rf0"])
                else f"{row['annual_sharpe_252_rf0']:.3f}",
            }
        )
    benefit_text = (
        "待补数据，当前不能计算避亏与错过盈利。"
        if b_status == "pending_spot_data"
        else (
            f"已知报价过滤且 A 完成的交易 {sums['filtered_eligible_closed_A_trades']} 笔；"
            f"避开的亏损 {sums['avoided_losses_cny']:,.2f} 元；错过的盈利 {sums['missed_profits_cny']:,.2f} 元。"
            f"缺报价 {sums['missing_eligible_signals']} 个可入场信号，未计入避亏。"
        )
    )

    figure = go.Figure()
    plt.style.use("dark_background")
    fig, ax = plt.subplots(figsize=(11, 4.5), layout="constrained")
    for variant, equity, color in [("A", a_equity, "#d6af63"), ("B", b_equity, "#5bd1cf")]:
        if equity.empty:
            continue
        figure.add_trace(
            go.Scatter(x=equity.date, y=equity.nav, name=variant, line={"color": color})
        )
        ax.plot(equity.date, equity.nav, label=variant, color=color)
    if b_equity.empty:
        ax.text(0.02, 0.04, "B: pending timestamped Henan spot data", transform=ax.transAxes)
        figure.add_annotation(
            xref="paper",
            yref="paper",
            x=0.02,
            y=0.04,
            showarrow=False,
            text="B 待补河南历史报价，未绘制虚构净值",
        )
    ax.set(title=path.name + " | LH MACD entry experiment", ylabel="Settlement NAV (initial = 1)")
    ax.grid(alpha=0.16)
    ax.legend()
    fig.savefig(path / "equity.png", dpi=150)
    plt.close(fig)
    figure.update_layout(
        template="plotly_dark",
        title="账户净值（逐日结算，初始资金=1）",
        xaxis_title="交易日",
        yaxis_title="净值",
        hovermode="x unified",
    )
    chart = figure.to_html(full_html=False, include_plotlyjs=True)
    method = """
<p>MACD(12,26,9)：递推 EMA（首个真实收盘价初始化，至少60条预热），DIF上穿DEA。
15:00上海时间确认，下一交易日开盘尝试一手；每个信号独立计时，可重叠；入场日记0，第10个交易日开盘尝试平仓。
开仓只尝试一次；平仓失败顺延逐日重试，未平仓单列。预定平仓进入交割月或超出实验末日的信号，两版均不做。
按真实合约分别计算，没有主力连续拼接、换月价格跳跃或参数优化。</p>
<p>净值=初始资金+已平仓扣费损益+未平仓按真实结算价盯市损益；分母为全部初始资金，包含闲置现金，非保证金收益率。
每日简单收益 E(t)/E(t-1)-1，首日前值为初始资金；包含空仓交易日。最大回撤从包含初始资金的净值峰值计算。
夏普=日收益均值/样本标准差(ddof=1)×√252，无风险利率0；零波动时留空。
年化收益=(期末净值)^(252/交易日数)-1。费用和滑点已计入成交与逐笔盈亏。</p>
<p>日线没有集合竞价成交量、逐笔盘口和历史涨跌停价。使用开盘价加不利滑点的<strong>撮合假设</strong>，不代表历史真实成交或保证可成交。
缺bar、零成交量、一字日保守拒绝并记录；其余开盘是否在涨跌停排队无法核验。单日全量OHLC/成交量仅作事后不可成交检查，不参与信号。
未重建券商动态保证金、临时费率和强平制度；若引擎强平或持仓缺结算则报错，不伪造完整结果。</p>
<p>现货仅使用 published_at ≤ 信号日15:00、quote_date≤信号日的记录，选择最新报价日及当时可见修订；
与完全相同来源、地区、series_id、单位在报价日前7个自然日的报价比较。最新报价超过7天、上周缺报价均单列缺失。
缺报价不算过滤获胜。无可靠序列时B标记待补数据，绩效和避亏／错盈留空。</p>
"""
    content = f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>LH local experiment</title>
<style>body{{background:#10151d;color:#e5edf5;font:15px/1.7 system-ui;max-width:1450px;margin:30px auto;padding:0 24px}}
a{{color:#5bd1cf}} table{{border-collapse:collapse;display:block;overflow:auto}}th,td{{padding:8px;border:1px solid #364354;white-space:nowrap}}h1,h2{{color:#d6af63}}</style>
<h1>生猪 MACD：等待河南现货上涨的入场对照</h1><p>B 状态：{html.escape(b_status)}</p>{chart}
<h2>实际运行汇总</h2>{pd.DataFrame(human_summary).to_html(index=False)}<p>{benefit_text}</p>
<h2>实际样本区间</h2>{coverage.to_html(index=False, na_rep="无交易")}
<p>避开的亏损、错过的盈利：见 <a href="filter_totals.json">分类汇总</a>；仅统计已知报价过滤且A完成的交易。</p>
<h2>口径及限制</h2>{method}<p>本次假设：{html.escape(str(assumptions))}</p>
<p>历史日历按大商所年度公告原文（海证期货转载）逐日整理，复用仓库 TradingCalendar；
公告备份哈希及逐合约缺失交易日列在manifest。部分交割月缺行情，当前规则在交割月前退出，未补造这些bar。
数据在2024-09-25的零结算值原样存档、标准视图置缺失，仅用于收盘价预热，不影响本次2025持仓估值。
RQAlpha日频open_auction事件的engine_time为00:00占位，只表示开盘撮合阶段，不是实际交易所成交时间。</p>
<h2>复核文件</h2><p>{" · ".join(f'<a href="{p.name}">{p.name}</a>' for p in sorted(path.glob("*.csv")))}</p>
<p><a href="manifest.json">参数、来源及代码哈希</a> · <a href="equity.png">静态净值图</a></p>
<h2>被现货条件过滤的信号</h2>{filtered.to_html(index=False, na_rep="缺失")}
<h2>缺报价的信号（单列）</h2>{missing.to_html(index=False, na_rep="缺失")}</html>"""
    (path / "report.html").write_text(content, encoding="utf-8")
    write_json(path / "manifest.json", provenance)
    return summaries
