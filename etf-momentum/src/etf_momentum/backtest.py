"""离线收盘到收盘回测。日历必须事先提供，禁止从价格尾行推断周末。"""
import json
from pathlib import Path

import numpy as np
import pandas as pd

from .config import load_data_config
from .data import load_prices_csv
from .risk import check_target, check_account


def momentum(prices, lookback):
    if type(lookback) is not int or lookback < 1:
        raise ValueError('lookback 必须为正整数')
    result = prices / prices.shift(lookback) - 1
    if not np.isfinite(result.iloc[lookback:].to_numpy()).all():
        raise ValueError('动量出现非有限数值')
    return result


def weights(row, top_n):
    if type(top_n) is not int or not 1 <= top_n <= len(row):
        raise ValueError('top_n 超出资产数量')
    if not np.isfinite(row.to_numpy()).all():
        raise ValueError('动量尚未就绪')
    out = row * 0.0
    out.loc[row.sort_values(ascending=False, kind='stable').index[:top_n]] = 1 / top_n
    return out


def simulate(prices, calendar, cfg, benchmark=False):
    """允许碎股；买卖滑点计入成交价，手续费按实际成交额计算。"""
    lookback, top_n = cfg['lookback_sessions'], cfg['top_n']
    if cfg.get('execution_delay_sessions', 1) != 1 or cfg.get('rebalance_frequency', 'weekly') != 'weekly' or cfg.get('weighting', 'equal') != 'equal':
        raise ValueError('当前仅支持每周等权、下一交易日收盘成交')
    if cfg.get('annual_risk_free_rate', 0) != 0:
        raise ValueError('当前夏普仅支持零无风险利率')
    if prices.empty or prices.index.has_duplicates or not prices.index.is_monotonic_increasing or not np.isfinite(prices.to_numpy()).all() or (prices <= 0).any().any():
        raise ValueError('价格必须为非空、日期递增唯一的有限正数表')
    mode = 'equal_weight' if benchmark is True else (benchmark or 'strategy')
    if mode not in ('strategy', 'equal_weight', 'spy_buy_hold'):
        raise ValueError('未知基准模式')
    if mode == 'spy_buy_hold' and 'SPY' not in prices:
        raise ValueError('SPY基准需要SPY列')
    entered = False
    mom = momentum(prices, lookback)
    weights(pd.Series(np.zeros(len(prices.columns)), index=prices.columns), top_n)
    for key in ['initial_cash', 'commission_bps', 'slippage_bps', 'annualization_sessions']:
        value = cfg[key]
        if type(value) not in (float, int) or not np.isfinite(value) or value < 0:
            raise ValueError(f'{key} 非法')
    if cfg['initial_cash'] <= 0 or cfg['annualization_sessions'] <= 0:
        raise ValueError('资金与年化频率必须为正')
    for key in ['min_average_exposure', 'min_average_turnover']:
        if type(cfg[key]) not in (int, float) or not np.isfinite(cfg[key]) or cfg[key] < 0:
            raise ValueError(f'{key} 必须是有限非负数')
    if cfg['min_average_exposure'] > 1 or type(cfg['max_empty_sessions']) is not int or cfg['max_empty_sessions'] < 0:
        raise ValueError('持仓约束配置非法')
    fee, slip = cfg['commission_bps']/10000, cfg['slippage_bps']/10000
    if fee >= 1 or slip >= 1:
        raise ValueError('成本比例必须小于1')
    if calendar.has_duplicates or not calendar.is_monotonic_increasing:
        raise ValueError('日历必须唯一递增')
    if not prices.index.isin(calendar).all():
        raise ValueError('价格包含日历外日期')
    expected = calendar[(calendar >= prices.index[0]) & (calendar <= prices.index[-1])]
    if not expected.equals(prices.index):
        raise ValueError('缺少预期交易日价格')
    # 日历必须覆盖样本最后一周的周日，或更远，避免把截断日期当周末。
    sunday = prices.index[-1].normalize() + pd.Timedelta(days=6-prices.index[-1].weekday())
    if calendar[-1] <= sunday:
        raise ValueError('日历须延伸到样本最后一周之后')
    week_ends = set(pd.Series(calendar, index=calendar).groupby(calendar.to_period('W-SUN')).max())
    start, end = pd.Timestamp(cfg['evaluation_start']), pd.Timestamp(cfg['evaluation_end'])
    if start > end or start not in prices.index or end not in prices.index:
        raise ValueError('评估起止日必须是价格观测日')
    shares = np.zeros(len(prices.columns))
    cash = float(cfg['initial_cash'])
    previous_nav = cash
    pending = None
    ledger, trades, signals = [], [], []
    for date, row in prices.iterrows():
        if date > end:
            break
        p = row.to_numpy()
        traded = 0.0
        fees = slippage = 0.0
        if date >= start and pending is not None:
            signal_date, target = pending
            check_target(target)
            before = cash + shares @ p
            old = shares * p
            # 求成交后净值 N，使 N + 滑点 + 手续费 = 成交前净值。
            def cost(nav):
                delta = target * nav - old
                execution = np.abs(delta) * (1 + slip * np.sign(delta))
                return np.abs(delta).sum()*slip + execution.sum()*fee
            low, high = 0.0, before
            for _ in range(100):
                mid = (low+high)/2
                if mid + cost(mid) > before:
                    high = mid
                else:
                    low = mid
            delta_shares = target * low / p - shares
            for i, quantity in enumerate(delta_shares):
                if quantity == 0:
                    continue
                execution_price = p[i]*(1+slip*np.sign(quantity))
                amount = abs(quantity)*execution_price
                commission = amount*fee
                cash -= quantity*execution_price + commission
                fees += commission
                slippage += abs(quantity)*p[i]*slip
                traded += amount
                trades.append(dict(date=date, signal_date=signal_date, symbol=row.index[i], quantity=quantity,
                                   close=p[i], execution_price=execution_price, commission=commission))
            shares += delta_shares
            pending = None
            entered = True
            if cash < -1e-7 or (shares < -1e-9).any():
                raise ValueError('现金或持仓对账失败')
        nav = cash + shares @ p
        check_account(cash, shares, nav)
        if date >= start:
            daily = dict(date=date, cash=cash, holdings_value=shares @ p, nav=nav,
                         daily_return=nav/previous_nav-1, exposure=(shares @ p)/nav,
                         turnover=traded/previous_nav, empty_day=bool(not np.any(shares > 1e-10) and traded == 0),
                         commission=fees, slippage=slippage)
            daily.update({f'shares_{s}': shares[i] for i,s in enumerate(row.index)})
            daily.update({f'weight_{s}': shares[i]*p[i]/nav for i,s in enumerate(row.index)})
            ledger.append(daily)
            previous_nav = nav
        if date in week_ends and mom.loc[date].notna().all():
            if mode == 'spy_buy_hold' and entered:
                continue
            if mode == 'spy_buy_hold':
                target = np.array([float(s == 'SPY') for s in row.index])
            else:
                target = np.ones(len(p))/len(p) if mode == 'equal_weight' else weights(mom.loc[date], top_n).to_numpy()
            # 前置历史可以产生首个评估日的待成交信号，但不能在评估前建仓。
            next_day = calendar[calendar.get_loc(date)+1]
            if next_day >= start:
                pending = (date, target)
                signals.append(dict(date=date, execution_date=next_day, **dict(zip(row.index,target))))
    return pd.DataFrame(ledger).set_index('date'), pd.DataFrame(trades), pd.DataFrame(signals)


def metrics(ledger, cfg):
    returns = ledger.daily_return
    nav = np.r_[cfg['initial_cash'], ledger.nav.to_numpy()]
    drawdown = nav/np.maximum.accumulate(nav)-1
    std = returns.std(ddof=1)
    exposure_ok = bool(ledger.exposure.mean() >= cfg['min_average_exposure'] and ledger.empty_day.sum() <= cfg['max_empty_sessions'])
    turnover_ok = bool(ledger.turnover.mean() >= cfg['min_average_turnover'])
    return dict(total_return=float(nav[-1]/nav[0]-1), max_drawdown=float(drawdown.min()),
                annualized_volatility=float(std*np.sqrt(cfg['annualization_sessions'])) if np.isfinite(std) else None,
                sharpe_zero_risk_free=float(returns.mean()/std*np.sqrt(cfg['annualization_sessions'])) if np.isfinite(std) and std > 1e-12 else None,
                positive_day_fraction=float((returns > 0).mean()), average_exposure=float(ledger.exposure.mean()),
                empty_sessions=int(ledger.empty_day.sum()), average_turnover=float(ledger.turnover.mean()),
                research_gate_pass=exposure_ok or turnover_ok, exposure_gate_pass=exposure_ok,
                turnover_gate_pass=turnover_ok, commission=float(ledger.commission.sum()),
                slippage=float(ledger.slippage.sum()), evaluation_sessions=len(ledger),
                official_eligibility='未评估：本地研究口径，不是官方比赛记录')


def run(config_path, output):
    config_path = Path(config_path)
    doc = json.loads(config_path.read_text(encoding='utf-8'))
    cfg = doc['simulation']
    root = config_path.parent.parent
    loaded = load_prices_csv(root/cfg['prices_file'], load_data_config(config_path))
    if not loaded.large_moves.empty:
        raise ValueError('存在大幅变动，须人工复核后再回测')
    calendar = pd.DatetimeIndex(pd.to_datetime(pd.read_csv(root/cfg['calendar_file'])['date'], format='%Y-%m-%d'))
    out = Path(output)
    out.mkdir(parents=True, exist_ok=True)
    summary = {}
    for name, benchmark in [('strategy', False), ('benchmark', True)]:
        ledger, trades, signals = simulate(loaded.prices, calendar, cfg, benchmark)
        ledger.to_csv(out/f'{name}_ledger.csv')
        trades.to_csv(out/f'{name}_trades.csv', index=False)
        signals.to_csv(out/f'{name}_signals.csv', index=False)
        summary[name] = metrics(ledger,cfg)
    (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    (out/'config_snapshot.json').write_text(json.dumps(doc,ensure_ascii=False,indent=2),encoding='utf-8')
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    for name in summary:
        frame = pd.read_csv(out/f'{name}_ledger.csv',index_col=0,parse_dates=True)
        plt.plot(frame.index, frame.nav/cfg['initial_cash'],label=name)
    plt.title('Synthetic example — not market performance')
    plt.ylabel('NAV / initial cash')
    plt.legend()
    plt.tight_layout()
    plt.savefig(out/'equity.png')
    plt.close()
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='仅离线模拟回测')
    parser.add_argument('--config', default='config/research.json')
    parser.add_argument('--output', default='reports/generated/demo')
    args = parser.parse_args()
    run(args.config,args.output)
