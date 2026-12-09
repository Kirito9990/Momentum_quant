"""Frozen five-factor ETF benchmark, execution and reproducible controls."""

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from .data_loader import trading_calendar
from .portfolio import execute_buffered_rebalance
from .v3_config import COSTS
from .v3_evaluation import competition_summary, fit_scalar, holm, metrics, paired_statistics
from .v3_execution import Book
from .v3_risk import risk_share, solve_erc
from .v5_baselines import baseline_windows, bottom_tail_mean

FACTORS = ("MTUM", "QUAL", "VLUE", "USMV", "SIZE")
TICKERS = (*FACTORS, "SPY", "SHY")
FIELDS = ("Adj Close", "Close", "Volume", "Dividends", "Stock Splits")
LAUNCH = dict(zip(FACTORS, ("2013-04-16", "2013-07-16", "2013-04-16", "2011-10-18", "2013-04-16")))
START, HOLD, END = pd.Timestamp("2019-07-01"), pd.Timestamp("2023-01-03"), pd.Timestamp("2026-11-30")
CAP = .35
MAIN = ("F0", "F1", "F2", "F3", "F4", "F5", "MktMatch")
COMPARISONS = (("F1", "F0"), ("F4", "F1"), ("F5", "MktMatch"), ("F4", "MktMatch"))
REGIMES = {"COVID": ("2020-02-19", "2020-04-30"), "2022": ("2022-01-01", "2022-12-31"),
           "2023_2024": ("2023-01-01", "2024-12-31")}


@dataclass(frozen=True)
class Result:
    book: Book
    contributions: pd.DataFrame


def load_prices(path: Path):
    raw = pd.read_csv(path, header=[0, 1], index_col=0, parse_dates=True, float_precision="round_trip")
    needed = pd.MultiIndex.from_product([FIELDS, TICKERS])
    if (not raw.index.is_unique or not raw.columns.is_unique or not raw.index.is_monotonic_increasing
            or not needed.isin(raw.columns).all() or raw.index[-1] != END):
        raise ValueError("ETF snapshot does not match the fixed symbol, field or end-date registry")
    calendar = trading_calendar(END, str(raw.index[0].date()))
    if not raw.index.equals(calendar[calendar <= END]):
        raise ValueError("ETF snapshot has unexpected calendar dates or missing sessions")
    quality = []
    first_dates = []
    for name in TICKERS:
        adj = raw[("Adj Close", name)]
        first = adj.first_valid_index()
        if first is None:
            raise ValueError(f"No listed history for {name}")
        if name in LAUNCH and (first < pd.Timestamp(LAUNCH[name]) or first > pd.Timestamp(LAUNCH[name]) + pd.Timedelta(days=7)):
            raise ValueError(f"First observed quote disagrees with registered launch for {name}")
        x = raw.loc[first:, pd.IndexSlice[list(FIELDS), name]].droplevel(1, axis=1)
        if not np.isfinite(x).all().all() or (x < 0).any().any() or (x[["Adj Close", "Close"]] <= 0).any().any():
            raise ValueError(f"Missing or invalid observations for {name}")
        dollar = (x.Close * x.Volume).rolling(30).mean().dropna()
        quality.append({"ticker": name, "first_observed": first, "end": END, "sessions": len(x),
                        "zero_volume_days": int(x.Volume.eq(0).sum()), "cash_distribution_days": int(x.Dividends.gt(0).sum()),
                        "split_days": int(x["Stock Splits"].gt(0).sum()), "min_30d_ADV_usd": dollar.min(),
                        "recent_30d_ADV_usd": dollar.iloc[-1], "sessions_ADV_below_1m": int(dollar.lt(1e6).sum()),
                        "max_abs_daily_total_return": x["Adj Close"].pct_change(fill_method=None).abs().max()})
        first_dates.append(first)
    start = max(first_dates)
    prices = raw["Adj Close"].loc[start:, list(TICKERS)]
    volume_ok = raw["Volume"].loc[start:, list(TICKERS)].gt(0)
    return prices, volume_ok, pd.DataFrame(quality)


def cap_map(raw, limit=CAP):
    if np.any(raw <= 0) or len(raw) * limit < 1 - 1e-13:
        raise ValueError("Weight budget cannot be filled with the chosen cap")
    free = np.ones(len(raw), dtype=bool)
    output = np.zeros(len(raw))
    while free.any():
        proposal = raw[free] / raw[free].sum() * (1 - output.sum())
        bound = proposal > limit + 1e-13
        if not bound.any():
            output[free] = proposal
            return output
        indices = np.flatnonzero(free)[bound]
        output[indices] = limit
        free[indices] = False
    return output


def bounded_erc(covariance, initial):
    def project(vector):
        low, high = float(vector.min() - CAP), float(vector.max())
        for _ in range(45):
            mid = (low + high) / 2
            if np.clip(vector - mid, 0., CAP).sum() > 1:
                low = mid
            else:
                high = mid
        return np.clip(vector - (low + high) / 2, 0., CAP)

    w = initial
    for _ in range(220):
        covw = covariance @ w
        variance = w @ covw
        if variance <= 0:
            return None
        contribution = w * covw / variance
        derivative = (np.diag(covw) + np.diag(w) @ covariance - np.outer(contribution, 2 * covw)) / variance
        delta = contribution - .2
        gradient = 2 * derivative.T @ delta
        loss = delta @ delta
        for rate in (.5, .1, .02, .004, .0008, .00016, .000032):
            candidate = project(w - rate * gradient)
            gap = candidate - w
            if np.abs(gap).max() <= 1e-9:
                return candidate
            residual = risk_share(candidate, covariance) - .2
            if residual @ residual <= loss + 1e-4 * gradient @ gap:
                w = candidate
                break
        else:
            return None
    return None


def risk_alloc(covariance):
    if (not np.isfinite(covariance).all()) or np.any(np.diag(covariance) <= 0):
        eq = np.full(len(FACTORS), 1 / len(FACTORS))
        return eq, eq, "degenerate_equal", np.nan
    raw = 1 / np.sqrt(np.diag(covariance))
    inverse = cap_map(raw)
    erc, fallback = solve_erc(covariance, raw / raw.sum())
    if not fallback and np.max(erc) > CAP:
        fitted = bounded_erc(covariance, cap_map(erc))
        if fitted is None:
            fallback = "capped_optimizer_failure"
        else:
            erc = fitted
    erc = inverse if fallback else erc
    residual = np.max(np.abs(risk_share(erc, covariance) - .2))
    return inverse, erc, fallback, residual


def plans(prices):
    dates = prices.index.to_series().groupby(prices.index.to_period("M")).last()
    factor = prices.loc[:, list(FACTORS)]
    daily = factor.pct_change(fill_method=None)
    active = factor.div(prices.SPY, axis=0)
    momentum = sum(active.pct_change(n, fill_method=None) for n in (63, 126, 252)) / 3
    tables = {key: {} for key in ("F1", "F2", "F3", "F4")}
    diagnostics = []
    for date in dates:
        if date == prices.index[-1]:
            continue
        history = daily.loc[:date].tail(60).dropna()
        tables["F1"][date] = np.r_[np.full(5, .2), 0., 0.]
        if len(history) == 60:
            iv, erc, fallback, residual = risk_alloc(history.cov().to_numpy())
            tables["F2"][date] = np.r_[iv, 0., 0.]
            tables["F3"][date] = np.r_[erc, 0., 0.]
            diagnostics.append({"signal": date, "erc_fallback": fallback, "max_abs_erc_share_error": residual,
                                "inverse_cap_binding": bool(np.isclose(iv, CAP).any()),
                                "erc_cap_binding": bool(np.isclose(erc, CAP).any())})
        row = momentum.loc[date]
        if row.notna().all():
            rank = sorted((ticker for ticker in FACTORS if row[ticker] > 0), key=lambda t: (-row[t], t))
            w = pd.Series(0., index=TICKERS)
            w.loc[rank[:2]] = .5
            w["SHY"] = 1 - w.sum()
            tables["F4"][date] = w.to_numpy()
    return tables, pd.DataFrame(diagnostics)


def invest(prices, start, targets, initial, fee, end=END, volume_ok=None):
    panel = prices.loc[start:end, list(TICKERS)]
    if panel.empty or panel.index[0] != start:
        raise ValueError("Execution starts on a valid shared session")
    growth = panel.div(panel.shift()).to_numpy()
    growth[0] = 1.
    executable = np.ones(panel.shape, dtype=bool) if volume_ok is None else volume_ok.loc[panel.index, list(TICKERS)].to_numpy()
    prior = [day for day in targets if day < start]
    pending = (max(prior), targets[max(prior)]) if prior else (None, initial)
    equity_rows, weight_rows, contributions, trades = [], [], [], []
    pos, cash = np.zeros(len(TICKERS)), 1.
    for day, factor, allow in zip(panel.index, growth, executable):
        opening = pos.sum() + cash
        contribution = pos * (factor - 1) / opening
        pos *= factor
        turnover, fees, rejected = 0., 0., 0
        if pending is not None:
            source, wanted = pending
            before = pos.copy()
            value = pos.sum() + cash
            delta = value * wanted - pos
            rejected = int(np.count_nonzero((~allow) & (np.abs(delta) > 1e-12)))
            directions = np.where(allow, np.sign(delta), 0.)
            pos, cash, turnover, fees = execute_buffered_rebalance(pos, cash, wanted, directions, fee)
            deltas = pos - before
            trades.extend((source, day, TICKERS[j], deltas[j], abs(deltas[j]) * fee)
                          for j in np.flatnonzero(np.abs(deltas) > 1e-13))
        nav = pos.sum() + cash
        one_day = nav / opening - 1
        equity_rows.append((nav, one_day, cash / nav, turnover, fees, rejected))
        weight_rows.append(pos / nav)
        contributions.append(np.r_[contribution, -fees / opening])
        pending = (day, targets[day]) if day in targets else None
    df = pd.DataFrame(equity_rows, index=panel.index, columns=["equity", "return", "cash_weight", "turnover", "fees", "no_volume_trade_legs"])
    weights = pd.DataFrame(weight_rows, index=panel.index, columns=TICKERS)
    parts = pd.DataFrame(contributions, index=panel.index, columns=[*TICKERS, "transaction_cost"])
    if not np.allclose(parts.sum(axis=1), df["return"], atol=2e-14):
        raise ValueError("Contribution and cash ledger do not reconcile")
    activity = pd.DataFrame(trades, columns=["signal_date", "execution_date", "ticker", "notional", "fee"])
    return Result(Book(df, weights, activity), parts)


def unit(name):
    w = np.zeros(len(TICKERS))
    w[TICKERS.index(name)] = 1.
    return w


def risk_calibration(prices, monthly, archive, volume_ok):
    v3 = archive.B_dual.loc[START:HOLD - pd.Timedelta(days=1)]
    target = v3.std(ddof=1) * np.sqrt(252)
    blend = {"F5": np.r_[np.full(5, .2), 0., 0.], "MktMatch": unit("SPY")}
    throttle, results = {}, []
    for name, risky in blend.items():
        def vol(fraction):
            w = risky * fraction + unit("SHY") * (1 - fraction)
            pending = {d: w for d in monthly}
            return invest(prices, START, pending, w, COSTS[0], v3.index[-1], volume_ok).book.daily["return"].std(ddof=1) * np.sqrt(252)
        w, realized, inside = fit_scalar(vol, target)
        throttle[name] = w * risky + (1 - w) * unit("SHY")
        results.append({"strategy": name, "risky_fraction": w, "v3b_target_ann_vol": target,
                        "fitted_ann_vol": realized, "residual": realized - target, "bracketed": inside,
                        "trained_until": v3.index[-1], "live_first_session": HOLD})
    return throttle, pd.DataFrame(results)


def ranges(index):
    output = {"common": index[index >= START], "holdout": index[index >= HOLD],
              "training": index[(index >= START) & (index < HOLD)], "long_window": index}
    output.update({name: index[(index >= a) & (index <= b)] for name, (a,b) in REGIMES.items()})
    return output


def pair_frame(book, reference, days):
    r = book.daily.loc[days, "return"]
    b = reference.daily.loc[days, "return"]
    active = r - b
    te = active.std(ddof=1) * np.sqrt(252)
    return r, b, te, active.mean() * 252 / te if te > 1e-14 else np.nan


def score(results, archive, f0, scope, fee):
    stat, contribution = [], []
    for name, result in results.items():
        for group, days in ranges(result.book.daily.index).items():
            if days.empty or (name in {"F5","MktMatch"} and group in {"common","long_window"}):
                continue
            if scope == "long" and group != "long_window" or scope == "common" and group == "long_window":
                continue
            book = result.book
            r, b, te, ir = pair_frame(book, f0, days)
            v1 = archive.V1.reindex(days)
            v3 = archive.B_dual.reindex(days)
            row = metrics(book, days)
            row["blocked_zero_volume_legs"] = int(book.daily.no_volume_trade_legs.loc[days].sum())
            row["mean_equity_pct"] = 100 * book.weights.loc[days, [*FACTORS,"SPY"]].sum(axis=1).mean()
            row.update({"scope":scope, "segment":group, "strategy":name, "fee_bps":round(fee*10000),
                        "first":days[0], "last":days[-1], "tracking_error_pct":100*te, "IR_vs_SPY":ir,
                        "market_beta":r.cov(b)/b.var(), "corr_v1_5bps":r.corr(v1) if v1.notna().all() else np.nan,
                        "corr_v3b_5bps":r.corr(v3) if v3.notna().all() else np.nan})
            stat.append(row)
            weights = (1 + r).cumprod().shift(fill_value=1.)
            linked = result.contributions.loc[days].mul(weights, axis=0).sum()
            if not np.isclose(linked.sum(), weights.iloc[-1]*(1+r.iloc[-1])-1, atol=1e-10):
                raise ValueError("Linked asset contribution does not match performance")
            contribution.extend({"scope":scope,"group":group,"strategy":name,"fee_bps":round(fee*10000),
                                 "asset":col,"cumulative_return_contribution":value} for col,value in linked.items())
    return stat, contribution


def inference(books, fee):
    record = []
    days = books["F0"].book.daily.index[books["F0"].book.daily.index >= HOLD]
    for a,b in COMPARISONS:
        left,right,te,ir = pair_frame(books[a].book,books[b].book,days)
        for row in paired_statistics(left,right):
            record.append({"candidate":a,"reference":b,"fee_bps":round(fee*10000),"holdout_IR":ir,
                           "holdout_tracking_error":te,**row})
    out = pd.DataFrame(record)
    primary = out.block.eq(20)
    out["holm_primary"] = holm(out.loc[primary,"one_sided_p"])
    return out


def verify_archived(archive, dates):
    if not archive.index.equals(dates[dates >= START]) or not np.isfinite(archive).all().all():
        raise ValueError("Frozen strategy references must match every shared date")
    return archive


def screening(books, cohort, archive):
    out = []
    for strategy in ("F5","F4"):
        form = cohort[(cohort.candidate==strategy) & (cohort.reference=="MktMatch")].set_index(["fee_bps","block"])
        main = form.loc[(15,20)]
        days=books[15]["MktMatch"].book.daily.index
        left = books[15][strategy].book
        right = books[15]["MktMatch"].book
        a,b=metrics(left,days),metrics(right,days)
        v1,v3=left.daily["return"].loc[days].corr(archive.V1),left.daily["return"].loc[days].corr(archive.B_dual)
        gates = {"positive_IR": main.holdout_IR>0, "sharpe_delta_at_least_0.10":a["Sharpe Ratio"]-b["Sharpe Ratio"]>=.1,
                 "drawdown_no_worse":a["Max Drawdown (%)"]>=b["Max Drawdown (%)"],
                 "positive_30bps_active":form.loc[(30,20),"CAGR_gap_pp"]>0,
                 "bootstrap_lower_positive":main.low95_pp>0,"holm_p_at_most_0.10":main.holm_primary<=.10,
                 "correlation_at_most_0.80":max(v1,v3)<=.8}
        out.append({"candidate":strategy,**gates,"eligible":all(gates.values())})
    return pd.DataFrame(out)


def sleeves(first,second,weight):
    """Carry two self-financing sleeves, with drift and inherited sleeve fees."""
    a,b=first.loc[second.index],second
    value_a,value_b=weight*(1+a).cumprod(),(1-weight)*(1+b).cumprod()
    value=value_a+value_b
    return value.div(value.shift(fill_value=1.))-1


def study(prices, archive, volume_ok):
    archive=verify_archived(archive,prices.index)
    registry, risk_targets = plans(prices)
    calibrated, cal = risk_calibration(prices, registry["F1"], archive, volume_ok)
    static = {"F0":unit("SPY"),"F1":np.r_[np.full(5,.2),0.,0.],"F2":unit("SHY"),
              "F3":unit("SHY"),"F4":unit("SHY")}
    long_first = prices.index[252]
    fees_out, contrib, windows, window_detail, tests, books = [], [], [], [], [], {}
    for fee in COSTS:
        k=round(fee*10000)
        whole={name:invest(prices,START,registry.get(name,{}),w,fee,volume_ok=volume_ok) for name,w in static.items()}
        for name,target in calibrated.items():
            agenda = {d:target for d in registry["F1"] if d >= HOLD}
            whole[name] = invest(prices,HOLD,agenda,target,fee,volume_ok=volume_ok)
        books[k]=whole
        rows, additions=score(whole,archive,whole["F0"].book,"common",fee)
        fees_out.extend(rows)
        contrib.extend(additions)
        long={name:invest(prices,long_first,registry.get(name,{}),w,fee,volume_ok=volume_ok) for name,w in static.items()}
        extra, long_combined=score(long,archive,long["F0"].book,"long",fee)
        fees_out.extend(extra)
        contrib.extend(long_combined)
        tests.append(inference(whole,fee))
        stop=whole["MktMatch"].book.daily.index
        anchor=Book(whole["F0"].book.daily.loc[stop],whole["F0"].book.weights.loc[stop],pd.DataFrame())
        for name in MAIN:
            full=whole[name].book
            book=Book(full.daily.loc[stop],full.weights.loc[stop],pd.DataFrame())
            for width in (21,42,63):
                result=baseline_windows(book,anchor,width)
                summary=competition_summary(result,name,width,"holdout_carried_path_vs_F0")
                summary["win_rate_vs_F0"]=summary.pop("win_rate_vs_V1")
                windows.append({"fee_bps":k,**summary,"bottom_5pct":bottom_tail_mean(result.net_return),
                                "positive_5_session_fraction":result.positive_complete_5_session_blocks.median()})
                result=result.rename(columns={"beats_V1":"beats_F0"})
                window_detail.append(result.assign(fee_bps=k, strategy=name,sessions_per_window=width))
    pair=pd.concat(tests,ignore_index=True)
    gate=screening(books,pair,archive)
    h = books[15]["MktMatch"].book.daily.index
    correlations = prices.loc[h,list(FACTORS)].pct_change(fill_method=None).dropna().corr()
    out = {"metrics":pd.DataFrame(fees_out),"contributions":pd.DataFrame(contrib),"risk_fit":cal,
           "erc_checks":risk_targets,"correlations_holdout":correlations.rename_axis("ticker").reset_index(),
           "paired_bootstrap":pair,"review_gates":gate,"contest_summary":pd.DataFrame(windows),
           "contest_windows":pd.concat(window_detail,ignore_index=True)}
    chosen=gate.loc[gate.eligible,"candidate"]
    if len(chosen):
        live=books[5][chosen.iloc[0]].book.daily["return"].loc[h]
        control=books[5]["MktMatch"].book.daily["return"]
        blend=[]
        for benchmark in ("V1_no_daily_macro","B_dual"):
            for weight in (.8,.7):
                for sleeve, label in ((live, chosen.iloc[0]),(control,"MktMatch")):
                    combined=sleeves(archive[benchmark],sleeve,weight)
                    nav=(1+combined).cumprod()
                    blend.append({"base":benchmark,"factor_sleeve":label,"base_fraction":weight,
                                  "final_return":nav.iloc[-1]-1,"annualized_return":nav.iloc[-1]**(252/len(nav))-1,
                                  "max_drawdown":(nav/nav.cummax().clip(lower=1)-1).min()})
        out["fusion"] = pd.DataFrame(blend)
    return out
