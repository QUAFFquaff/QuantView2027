"""Plot locally collected LH quotes and distinguish closing from intraday lows.

From the repository root: conda activate research; python research/plot_lh.py
Network access is opt-in with --fetch-reference. No database or backtest writes.
"""
# ruff: noqa: E402 -- configure the local font cache before plotting imports
from __future__ import annotations

import argparse
import hashlib
import html
import io
import json
import os
import webbrowser
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("MPLCONFIGDIR", str(ROOT / "research/data/matplotlib_cache"))

import numpy as np
import pandas as pd

REFERENCE_ROOT = ROOT / "research/data/lh_reference/LH0"
SINA_URL = (
    "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/"
    "var%20_V21052021_4_12=/InnerFuturesNewService.getDailyKLine"
)
COLORS = ["#e8bc66", "#70b9ff", "#5fd0b4", "#c89ef3", "#ed8e9d", "#b7cc76"]
BACKGROUND, PANEL, TEXT, GRID = "#0e1420", "#151e2c", "#dce6f2", "#2a3546"


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")


def read_quotes(path, *, contracts=True):
    frame = pd.read_csv(path, parse_dates=["trade_date"])
    required = {"trade_date", "open", "high", "low", "close"}
    if contracts:
        required |= {"contract_code", "volume", "open_interest"}
    if required - set(frame):
        raise ValueError("Missing quote columns: " + str(sorted(required - set(frame))))
    frame["trade_date"] = pd.to_datetime(frame.trade_date, errors="raise").dt.normalize()
    if frame.empty or frame.trade_date.isna().any():
        raise ValueError("Empty quotes or invalid dates")
    if contracts:
        if not frame.contract_code.astype("string").str.fullmatch(r"LH\d{2}(?:01|03|05|07|09|11)", na=False).all():
            raise ValueError("Expected actual LH YYMM contracts")
        keys = ["contract_code", "trade_date"]
    else:
        keys = ["trade_date"]
    if frame.duplicated(keys).any():
        raise ValueError("Duplicate contract/date quotes")
    for column in ("open", "high", "low", "close", "volume", "open_interest"):
        if column in frame:
            frame[column] = pd.to_numeric(frame[column], errors="raise")
            if not np.isfinite(frame[column]).all():
                raise ValueError("Non-finite values: " + column)
    if (frame[["open", "high", "low", "close"]] <= 0).any().any():
        raise ValueError("Non-positive OHLC price")
    if (frame.high < frame[["open", "close", "low"]].max(axis=1)).any() or (
        frame.low > frame[["open", "close", "high"]].min(axis=1)
    ).any():
        raise ValueError("Inconsistent OHLC prices")
    for column in ("volume", "open_interest"):
        if column in frame and ((frame[column] < 0) | frame[column].mod(1).ne(0)).any():
            raise ValueError("Expected non-negative contract counts: " + column)
    return frame.sort_values(keys).reset_index(drop=True)


def choose_contract(history, contract=None):
    latest_date = history.trade_date.max()
    current = history.loc[history.trade_date.eq(latest_date)]
    if contract is not None:
        if contract not in set(current.contract_code):
            raise ValueError(f"{contract} has no bar on {latest_date.date()}")
        return contract
    # Point-in-time selection only at this snapshot; do not backdate a main chain.
    return current.sort_values(
        ["open_interest", "volume", "contract_code"], ascending=[False, False, True]
    ).iloc[0].contract_code


def summarize_series(frame, symbol, scope, *, as_of=None):
    data = frame.sort_values("trade_date")
    if as_of is not None:
        data = data.loc[data.trade_date.le(pd.Timestamp(as_of))]
    if data.empty:
        raise ValueError("No bars at or before the requested cutoff")
    last, prior = data.iloc[-1], data.iloc[:-1]
    closing_low = data.loc[data.close.idxmin()]
    intraday_low = data.loc[data.low.idxmin()]
    prior_close = float(prior.close.min()) if len(prior) else None
    prior_low = float(prior.low.min()) if len(prior) else None
    return {
        "symbol": symbol, "scope": scope,
        "sample_start": data.trade_date.min().date().isoformat(),
        "as_of": last.trade_date.date().isoformat(), "sample_rows": len(data),
        "latest_close": float(last.close), "latest_low": float(last.low),
        "min_close": float(closing_low.close),
        "min_close_date": closing_low.trade_date.date().isoformat(),
        "min_low": float(intraday_low.low),
        "min_low_date": intraday_low.trade_date.date().isoformat(),
        "prior_min_close": prior_close, "prior_min_low": prior_low,
        "closing_sample_record": bool(np.isclose(last.close, closing_low.close, rtol=0, atol=1e-8)),
        "intraday_sample_record": bool(np.isclose(last.low, intraday_low.low, rtol=0, atol=1e-8)),
        "new_closing_low": bool(last.close < prior_close - 1e-8) if prior_close is not None else None,
        "new_intraday_low": bool(last.low < prior_low - 1e-8) if prior_low is not None else None,
        "close_above_min_close_pct": float((last.close / closing_low.close - 1) * 100),
        "close_above_min_low_pct": float((last.close / intraday_low.low - 1) * 100),
    }


def prepare_selected(history, contract, lookback):
    full = history.loc[history.contract_code.eq(contract)].sort_values("trade_date").copy()
    full["ma20"] = full.close.rolling(20, min_periods=20).mean()
    full["ma60"] = full.close.rolling(60, min_periods=60).mean()
    start = full.trade_date.max() - pd.Timedelta(days=lookback - 1)
    return full, full.loc[full.trade_date.ge(start)].copy()


def fetch_reference():
    import requests

    response = requests.get(SINA_URL, params={"symbol": "LH0", "type": "2021_04_12"}, timeout=(10, 30))
    response.raise_for_status()
    REFERENCE_ROOT.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(response.content).hexdigest()
    raw = REFERENCE_ROOT / (digest + ".jsonp")
    if not raw.exists():
        raw.write_bytes(response.content)
    records = json.loads(response.text.split("=(", 1)[1].rsplit(");", 1)[0])
    data = pd.DataFrame(records).rename(columns={
        "d": "trade_date", "o": "open", "h": "high", "l": "low", "c": "close",
        "v": "volume", "p": "open_interest", "s": "settlement",
    })
    normalized = data.to_csv(index=False).encode("utf-8-sig")
    data = read_quotes(io.BytesIO(normalized), contracts=False)
    csv_digest = hashlib.sha256(normalized).hexdigest()
    target = REFERENCE_ROOT / (digest + "." + csv_digest[:12] + ".csv")
    if not target.exists():
        target.write_bytes(normalized)
    if sha256(raw) != digest or sha256(target) != csv_digest:
        raise ValueError("Existing versioned reference snapshot hash mismatch")
    metadata = {
        "symbol": "LH0", "source": "Sina provider continuous daily series",
        "roll_method": "provider-defined, not independently verified",
        "url": response.url, "fetched_at": datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(),
        "raw_file": raw.name, "raw_sha256": digest, "file": target.name, "sha256": sha256(target),
        "first_date": data.trade_date.min().date().isoformat(),
        "last_date": data.trade_date.max().date().isoformat(), "rows": len(data),
    }
    write_json(REFERENCE_ROOT / "latest.json", metadata)


def load_reference(path=None):
    if path:
        path = Path(path).resolve()
        return read_quotes(path, contracts=False), {"file_path": str(path), "sha256": sha256(path), "source": "user-supplied LH0 reference"}
    pointer = REFERENCE_ROOT / "latest.json"
    if not pointer.exists():
        return None, None
    metadata = json.loads(pointer.read_text(encoding="utf-8"))
    path = REFERENCE_ROOT / metadata["file"]
    raw = REFERENCE_ROOT / metadata["raw_file"]
    if sha256(path) != metadata["sha256"] or sha256(raw) != metadata["raw_sha256"]:
        raise ValueError("LH0 reference cache hash mismatch")
    return read_quotes(path, contracts=False), {**metadata, "file_path": str(path)}


def set_mpl_style():
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    plt.rcParams.update({
        "font.sans-serif": ["Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "DejaVu Sans"],
        "axes.unicode_minus": False, "figure.facecolor": BACKGROUND, "axes.facecolor": PANEL,
        "axes.edgecolor": GRID, "axes.labelcolor": TEXT, "text.color": TEXT,
        "xtick.color": TEXT, "ytick.color": TEXT, "grid.color": GRID, "grid.alpha": 0.6,
        "savefig.facecolor": BACKGROUND, "font.size": 10,
    })
    return plt


def save_static(selected, stats, reference, reference_stats, output, lookback):
    import matplotlib.dates as mdates

    plt = set_mpl_style()
    fig, axes = plt.subplots(3, 1, figsize=(14, 9), sharex=True,
                             gridspec_kw={"height_ratios": [3, 1, 1]}, layout="constrained")
    axes[0].fill_between(selected.trade_date, selected.low, selected.high, color=COLORS[1], alpha=0.17, label="日内高低区间")
    axes[0].plot(selected.trade_date, selected.close, color=COLORS[0], lw=1.8, label="收盘")
    for column, color in (("ma20", COLORS[2]), ("ma60", COLORS[3])):
        axes[0].plot(selected.trade_date, selected[column], color=color, lw=1, label=column.upper())
    axes[0].axhline(stats["min_close"], color=COLORS[0], ls="--", lw=0.8, label=f"样本最低收盘 {stats['min_close']:,.0f}")
    axes[0].axhline(stats["min_low"], color=COLORS[4], ls=":", lw=1, label=f"样本最低盘中 {stats['min_low']:,.0f}")
    last = selected.iloc[-1]
    axes[0].scatter([last.trade_date], [last.close], color=COLORS[0], s=32, zorder=5)
    axes[0].annotate(f"收盘 {last.close:,.0f}", (last.trade_date, last.close), xytext=(-10, 14), textcoords="offset points", ha="right", color=COLORS[0])
    axes[0].set_ylabel("价格（元/吨）")
    axes[0].legend(loc="upper right", ncol=2, fontsize=8, facecolor=PANEL, labelcolor=TEXT, edgecolor=GRID)
    up = np.where(selected.close >= selected.open, COLORS[4], COLORS[2])
    axes[1].bar(selected.trade_date, selected.volume / 10000, color=up, width=0.8, alpha=0.8)
    axes[1].set_ylabel("成交量（万手）")
    axes[2].plot(selected.trade_date, selected.open_interest / 10000, color=COLORS[1])
    axes[2].set_ylabel("持仓量（万手）")
    axes[2].xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
    for axis in axes:
        axis.grid(True)
    fig.suptitle(f"{stats['symbol']} 日线 · 截至 {stats['as_of']} · 展示近 {lookback} 个自然日\n最低值按完整可得合约样本计算；MA 使用窗口前历史预热", fontsize=13)
    fig.savefig(output / "selected_contract.png", dpi=160)
    plt.close(fig)
    if reference is None:
        return
    fig, axes = plt.subplots(2, 1, figsize=(14, 8), layout="constrained", gridspec_kw={"height_ratios": [1.4, 1]})
    recent = reference.loc[reference.trade_date >= reference.trade_date.max() - pd.Timedelta(days=lookback - 1)]
    for axis, data, title in ((axes[0], reference, "全部可得参考历史"), (axes[1], recent, f"近 {lookback} 个自然日")):
        axis.plot(data.trade_date, data.close, color=COLORS[0], lw=1.4, label="收盘")
        axis.plot(data.trade_date, data.low, color=COLORS[4], lw=0.7, alpha=0.7, label="日内最低")
        axis.axhline(reference_stats["min_low"], color=COLORS[4], ls=":", lw=1)
        axis.axhline(reference_stats["min_close"], color=COLORS[0], ls="--", lw=0.8)
        axis.grid(True)
        axis.set_ylabel("元/吨")
        axis.set_title(title, fontsize=10, loc="left")
        axis.legend(facecolor=PANEL, labelcolor=TEXT, edgecolor=GRID)
    axes[0].xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
    axes[1].xaxis.set_major_formatter(mdates.DateFormatter("%m-%d"))
    axes[0].set_xlim(reference.trade_date.min(), reference.trade_date.max() + pd.Timedelta(days=5))
    for field, color, offset in (("min_close", COLORS[0], (-12, 48)), ("min_low", COLORS[4], (-12, 18))):
        day, value = pd.Timestamp(reference_stats[field + "_date"]), reference_stats[field]
        if day < recent.trade_date.min() or day > recent.trade_date.max():
            continue
        axes[1].scatter([day], [value], color=color, zorder=6)
        axes[1].annotate(f"{day:%m-%d}  {value:,.0f}", (day, value), xytext=offset,
                         textcoords="offset points", ha="right", color=color,
                         bbox={"facecolor": PANEL, "edgecolor": "none", "alpha": 0.9})
    fig.suptitle(f"新浪 LH0 连续参考 · {reference_stats['sample_start']}—{reference_stats['as_of']}\n供应商换月口径；未自行后复权，不作为真实合约收益序列", fontsize=13)
    fig.savefig(output / "continuous_history.png", dpi=160)
    plt.close(fig)


def plotly_figures(selected, history, reference, contract, lookback):
    import plotly.graph_objects as go
    from plotly.subplots import make_subplots

    common = dict(template="plotly_dark", paper_bgcolor=BACKGROUND, plot_bgcolor=PANEL,
                  font={"color": TEXT}, margin={"l": 60, "r": 25, "t": 85, "b": 45},
                  legend={"orientation": "h", "x": 0, "xanchor": "left", "y": 1.02,
                          "yanchor": "bottom", "font": {"size": 12}}, hovermode="x unified")
    fig = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.04,
                        row_heights=[0.62, 0.18, 0.20])
    fig.add_trace(go.Candlestick(x=selected.trade_date, open=selected.open, high=selected.high,
                                 low=selected.low, close=selected.close, name=contract,
                                 increasing_line_color=COLORS[4], decreasing_line_color=COLORS[2]), row=1, col=1)
    for name, color in (("ma20", COLORS[0]), ("ma60", COLORS[3])):
        fig.add_trace(go.Scatter(x=selected.trade_date, y=selected[name], name=name.upper(), line={"color": color, "width": 1.2}), row=1, col=1)
    fig.add_trace(go.Bar(x=selected.trade_date, y=selected.volume, name="成交量（手）", marker_color=COLORS[2]), row=2, col=1)
    fig.add_trace(go.Scatter(x=selected.trade_date, y=selected.open_interest, name="持仓量（手）", line_color=COLORS[1]), row=3, col=1)
    fig.update_layout(**common, height=700, meta={"chart_title": f"{contract} · OHLC / 成交量 / 持仓量"}, xaxis_rangeslider_visible=False)
    fig.update_yaxes(title_text="元/吨", row=1, col=1)
    figs = [fig]
    overview = go.Figure()
    as_of = history.trade_date.max()
    start = as_of - pd.Timedelta(days=lookback - 1)
    current_codes = sorted(history.loc[history.trade_date.eq(as_of), "contract_code"])
    for index, code in enumerate(current_codes):
        data = history.loc[history.contract_code.eq(code) & history.trade_date.ge(start)]
        overview.add_trace(go.Scatter(x=data.trade_date, y=data.close, name=code,
                                     line_color=COLORS[index % len(COLORS)], connectgaps=False))
    overview.update_layout(**common, height=460, meta={"chart_title": "当前各合约收盘对照 · 不拼接、不回填"}, yaxis_title="元/吨")
    figs.append(overview)
    if reference is not None:
        long = go.Figure()
        long.add_trace(go.Scatter(x=reference.trade_date, y=reference.close, name="LH0 收盘", line_color=COLORS[0]))
        long.add_trace(go.Scatter(x=reference.trade_date, y=reference.low, name="LH0 日内最低", line={"color": COLORS[4], "width": 0.8}, opacity=0.65))
        long.update_layout(**common, height=520, meta={"chart_title": "新浪 LH0 连续参考 · 可拖动缩放"}, yaxis_title="元/吨",
                           xaxis={"rangeslider": {"visible": True, "thickness": 0.08}})
        figs.append(long)
    return figs


def export_report(output, history, selected, contract_stats, reference, reference_stats,
                  reference_meta, provenance, lookback, warnings):
    import plotly.io as pio

    summary = pd.DataFrame(contract_stats + ([reference_stats] if reference_stats else []))
    summary.to_csv(output / "low_summary.csv", index=False, encoding="utf-8-sig")
    selected.to_csv(output / "selected_chart_data.csv", index=False, encoding="utf-8-sig")
    selected_stats = next(x for x in contract_stats if x["symbol"] == provenance["selected_contract"])
    save_static(selected, selected_stats, reference, reference_stats, output, lookback)
    source = reference_stats or selected_stats
    scope_label = ("LH0 参考日线样本（用户提供）" if reference_meta and reference_meta.get("source") == "user-supplied LH0 reference"
                   else "新浪 LH0 连续日线样本") if reference_stats else "所选真实合约可得样本（不等于上市以来）"
    conclusion = "；".join([
        "当日盘中低点刷新样本最低" if source["new_intraday_low"] else ("当日盘中低点触及样本最低" if source["intraday_sample_record"] else "当日盘中低点未触及样本最低"),
        "收盘刷新样本最低" if source["new_closing_low"] else ("收盘触及样本最低" if source["closing_sample_record"] else "收盘未刷新样本最低"),
    ])
    cards = "".join(f'<div class="card"><span>{html.escape(label)}</span><strong>{html.escape(value)}</strong></div>' for label, value in [
        ("数据截至", source["as_of"]),
        ("图中合约 / 收盘", f'{selected_stats["symbol"]} / {selected_stats["latest_close"]:,.0f}'),
        (f'{source["symbol"]} 最新收盘 · 元/吨', f'{source["latest_close"]:,.0f}'),
        (f'{source["symbol"]} 最低收盘 · 元/吨', f'{source["min_close"]:,.0f} / {source["min_close_date"]}'),
        (f'{source["symbol"]} 最低盘中 · 元/吨', f'{source["min_low"]:,.0f} / {source["min_low_date"]}'),
    ])
    columns = ["symbol", "sample_start", "sample_rows", "latest_close", "min_close", "min_close_date", "min_low", "min_low_date"]
    table = summary[columns].rename(columns={"symbol": "合约/序列", "sample_start": "样本起点", "sample_rows": "日线数",
        "latest_close": "最新收盘", "min_close": "最低收盘", "min_close_date": "最低收盘日", "min_low": "最低盘中", "min_low_date": "最低盘中日"}).to_html(index=False, border=0, float_format=lambda v: f"{v:,.0f}", escape=True)
    figures = plotly_figures(selected, history, reference, provenance["selected_contract"], lookback)
    # HTML headings wrap in normal document flow. Keeping them outside Plotly
    # prevents title/legend collisions when a horizontal legend wraps on resize.
    chart_html = "".join(
        '<section class="chart"><h2 class="chart-heading">'
        + html.escape(f.layout.meta["chart_title"]) + '</h2>'
        + pio.to_html(f, full_html=False, include_plotlyjs=True if i == 0 else False,
                      config={"responsive": True, "displaylogo": False})
        + '</section>' for i, f in enumerate(figures)
    )
    notes = [
        f'最低值按全部可得样本计算，图形窗口仅为近 {lookback} 个自然日；MA20/60 使用完整合约历史预热。',
        '当前主力仅按截至日持仓量选择，同持仓按成交量排序；未向前回溯拼接主力价格。',
        'LH0 为新浪供应商连续序列，换月与复权规则未独立认证；结论限于该参考样本，不等同全交易所所有合约的逐笔历史最低。',
        '数据为已完成日线，不表示报告打开时的实时价格；不对缺口补价格。',
        *warnings,
    ]
    if reference_meta and reference_meta.get("url"):
        notes.append("参考数据源：" + reference_meta["url"])
    note_html = "".join("<li>" + html.escape(note) + "</li>" for note in notes)
    page = f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>LH 行情与历史低点</title>
<style>body{{background:{BACKGROUND};color:{TEXT};font:15px/1.7 "Microsoft YaHei",sans-serif;margin:0}}main{{max-width:1400px;margin:auto;padding:28px}}h1{{margin:0}}.muted,span{{color:#98abc1}}.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin:22px 0}}.card,.notice{{background:{PANEL};border:1px solid {GRID};border-radius:10px;padding:16px}}.card span,.card strong{{display:block}}.card strong{{font-size:20px;margin-top:8px}}.notice{{border-left:4px solid {COLORS[0]}}}.chart{{margin:30px 0;min-width:0}}.chart-heading{{font-size:20px;line-height:1.5;margin:0 0 8px;overflow-wrap:anywhere}}.chart .plotly-graph-div{{width:100%;min-width:0}}table{{border-collapse:collapse;width:100%;white-space:nowrap}}td,th{{padding:9px 12px;border-bottom:1px solid {GRID};text-align:right}}td:first-child,th:first-child{{text-align:left}}.scroll{{overflow:auto}}a{{color:{COLORS[1]}}}li{{margin:6px 0;overflow-wrap:anywhere}}@media(max-width:600px){{main{{padding:14px}}.chart-heading{{font-size:17px}}}}</style></head>
<body><main><h1>LH 行情与历史低点</h1><div class="muted">{html.escape(scope_label)} · 离线交互报告 · 单位：元/吨</div><div class="cards">{cards}</div>
<div class="notice"><b>{html.escape(conclusion)}</b><br>样本：{source['sample_start']}—{source['as_of']}，共 {source['sample_rows']} 个日线观测。</div>
{chart_html}<h2>逐合约低点核对</h2><div class="scroll">{table}</div><h2>数据口径</h2><ul>{note_html}</ul><p><a href="low_summary.csv">下载低点明细 CSV</a> · <a href="selected_contract.png">所选合约 PNG</a> · <a href="manifest.json">来源与哈希</a></p></main></body></html>'''
    (output / "index.html").write_text(page, encoding="utf-8")
    write_json(output / "atl_check.json", {"scope": scope_label, "conclusion": conclusion,
                                         "reference": reference_stats, "selected_contract": selected_stats,
                                         "reference_coverage_verified_against_exchange_calendar": False})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, help="Full contract-history CSV; defaults to latest LH collection")
    parser.add_argument("--contract", type=str.upper, help="Actual contract; defaults to latest largest open interest")
    parser.add_argument("--lookback", type=int, default=90, help="Chart window in natural days; minima use full input")
    parser.add_argument("--reference", type=Path, help="Local LH0 CSV instead of the archived reference")
    parser.add_argument("--fetch-reference", action="store_true", help="Explicitly refresh and archive Sina LH0")
    parser.add_argument("--output", type=Path, help="New output directory; existing paths refused")
    parser.add_argument("--open", action="store_true", help="Open the generated local HTML in a browser")
    args = parser.parse_args()
    if args.lookback < 2:
        parser.error("lookback must be at least 2")
    warnings = []
    if args.input:
        input_path = args.input.resolve()
        collection = None
    else:
        pointer = ROOT / "research/data/lh_recent/latest.json"
        collection = json.loads(pointer.read_text(encoding="utf-8"))
        input_path = Path(collection["history_csv"])
        if collection.get("status") != "completed":
            warnings.append("采集清单存在源数据缺口，详见原始采集目录的 coverage.csv；图中未补造。")
    history = read_quotes(input_path)
    contract = choose_contract(history, args.contract)
    _full, selected = prepare_selected(history, contract, args.lookback)
    as_of = history.trade_date.max()
    current_codes = set(history.loc[history.trade_date.eq(as_of), "contract_code"])
    statistics = [summarize_series(g, c, "available_actual_contract_history")
                  for c, g in history.groupby("contract_code") if c in current_codes]
    if args.fetch_reference:
        try:
            fetch_reference()
        except Exception as error:
            warnings.append("参考更新失败；若有已校验缓存则使用旧快照：" + str(error))
    reference, reference_meta = load_reference(args.reference)
    reference_stats = None
    if reference is not None:
        reference = reference.loc[reference.trade_date.le(as_of)].copy()
        reference_stats = summarize_series(reference, "LH0", "sina_provider_continuous_history")
        if reference.trade_date.max() != as_of:
            warnings.append("LH0 与所选合约截止日期不同，不能当成同日市场对照。")
        if reference.trade_date.min() > pd.Timestamp("2021-01-08"):
            warnings.append("LH0 参考样本未覆盖上市初期，不能据此确认上市以来最低。")
        selected_stats = next(x for x in statistics if x["symbol"] == contract)
        if not np.isclose(reference_stats["latest_close"], selected_stats["latest_close"]):
            warnings.append("LH0 最新收盘与本地持仓量主力不同，供应商主连可能使用其他合约。")
    else:
        warnings.append("无 LH0 参考序列，仅展示真实合约样本低点；可用 --fetch-reference 显式获取参考。")
    instant = datetime.now(ZoneInfo("Asia/Shanghai"))
    output = (args.output or ROOT / "research/results/lh_market" / instant.strftime("%Y%m%d_%H%M%S_%f")).resolve()
    output.mkdir(parents=True, exist_ok=False)
    provenance = {"created_at": instant.isoformat(), "input": str(input_path), "input_sha256": sha256(input_path),
                  "collection": collection, "selected_contract": contract,
                  "selection_rule": "explicit --contract" if args.contract else "largest open_interest on latest data date; volume tie break",
                  "current_oi_main_contract": choose_contract(history),
                  "as_of": as_of.date().isoformat(), "chart_lookback_calendar_days": args.lookback,
                  "minima_scope": "all available input observations, independent of chart window",
                  "reference": reference_meta, "script_sha256": sha256(__file__), "warnings": warnings}
    export_report(output, history, selected, statistics, reference, reference_stats,
                  reference_meta, provenance, args.lookback, warnings)
    write_json(output / "manifest.json", provenance)
    pointer = ROOT / "research/results/lh_market/latest.json"
    pointer.parent.mkdir(parents=True, exist_ok=True)
    write_json(pointer, {"path": str(output), "report": str(output / "index.html")})
    print(json.dumps({"contract": contract, "as_of": provenance["as_of"], "reference": reference_stats,
                      "selected_contract": next(x for x in statistics if x["symbol"] == contract),
                      "report": str(output / "index.html")}, ensure_ascii=False, indent=2))
    if args.open:
        webbrowser.open((output / "index.html").as_uri())


if __name__ == "__main__":
    main()
