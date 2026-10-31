import numpy as np
import pandas as pd
import pytest
from pandas.testing import assert_frame_equal
from etf_momentum.backtest import momentum, weights, simulate, metrics


def case():
    dates=pd.bdate_range('2024-01-01',periods=15)
    p=pd.DataFrame({'A':np.arange(100.,115.),'B':np.arange(100.,85.,-1),'C':100.},index=dates)
    c=dict(lookback_sessions=2,top_n=2,initial_cash=1000.,commission_bps=5.,slippage_bps=5.,annualization_sessions=252,evaluation_start='2024-01-01',evaluation_end='2024-01-19',min_average_exposure=.5,max_empty_sessions=10,min_average_turnover=1.)
    return p,pd.bdate_range('2024-01-01','2024-02-01'),c


def test_math():
    p=pd.DataFrame({'A':np.linspace(100,115,61),'B':np.linspace(200,194,61),'C':150.})
    m=momentum(p,60)
    assert m.iloc[:60].isna().all().all()
    np.testing.assert_allclose(m.iloc[60],[.15,-.03,0],atol=1e-14)
    np.testing.assert_allclose(weights(m.iloc[60],2),[.5,0,.5])


@pytest.mark.parametrize('bad',[0,-1,True,1.5])
def test_invalid(bad):
    with pytest.raises(ValueError): momentum(pd.DataFrame({'A':[1,2]}),bad)


def test_ties():
    np.testing.assert_allclose(weights(pd.Series([-1.,-1.,-2.]),2),[.5,.5,0])
    with pytest.raises(ValueError): weights(pd.Series([np.nan,1]),2)
    with pytest.raises(ValueError): weights(pd.Series([1]),2)


def test_execution():
    p,cal,c=case(); l,t,s=simulate(p,cal,c)
    assert t.iloc[0]['date']==pd.Timestamp('2024-01-08')
    assert t.iloc[0].signal_date==pd.Timestamp('2024-01-05')
    assert (l.loc[:'2024-01-05','nav']==1000).all()
    for date,row in l.iterrows():
        assert row.nav==pytest.approx(row.cash+sum(row['shares_'+n]*p.loc[date,n] for n in p))
        assert row.cash>=-1e-7
    day=l.loc['2024-01-08']
    assert day.nav==pytest.approx(1000-day.commission-day.slippage)
    assert l.loc['2024-01-09','nav']==pytest.approx(day.cash+sum(day['shares_'+n]*p.loc['2024-01-09',n] for n in p))
    assert metrics(l,c)['empty_sessions']==5


def test_future_and_prefix():
    p,cal,c=case(); l=simulate(p,cal,c)[0]
    q=p.copy();q.loc[q.index>'2024-01-12','A']*=2
    assert_frame_equal(l.loc[:'2024-01-12'],simulate(q,cal,c)[0].loc[:'2024-01-12'])
    assert_frame_equal(l.loc[:'2024-01-12'],simulate(p.loc[:'2024-01-12'],cal,dict(c,evaluation_end='2024-01-12'))[0])


def test_calendar():
    p,cal,c=case()
    with pytest.raises(ValueError): simulate(p.drop(p.index[2]),cal,c)
    with pytest.raises(ValueError): simulate(p,p.index,c)


def test_warmup():
    p,cal,c=case();c['lookback_sessions']=60
    l,t,s=simulate(p,cal,c)
    assert t.empty
    m=metrics(l,c)
    assert m['total_return']==0
    assert m['sharpe_zero_risk_free'] is None
    assert not m['research_gate_pass']


def test_spy_buy_hold_enters_once_and_does_not_rebalance():
    p,cal,c=case();p=p.rename(columns={'A':'SPY'})
    l,t,s=simulate(p,cal,c,'spy_buy_hold')
    assert t.symbol.tolist()==['SPY']
    assert len(s)==1
    assert l.iloc[-1]['shares_SPY']==pytest.approx(l.loc['2024-01-08','shares_SPY'])


def test_holiday_week_ends_on_thursday():
    p,cal,c=case()
    holiday=pd.Timestamp('2024-01-05')
    p=p.drop(holiday);cal=cal[cal!=holiday]
    l,t,s=simulate(p,cal,c)
    assert t.iloc[0].signal_date==pd.Timestamp('2024-01-04')
    assert t.iloc[0]['date']==pd.Timestamp('2024-01-08')


def test_no_signal_at_truncated_midweek():
    p,cal,c=case();c['evaluation_end']='2024-01-10'
    l,t,s=simulate(p.loc[:'2024-01-10'],cal,c)
    assert s.date.tolist()==[pd.Timestamp('2024-01-05')]


def test_metrics_hand_calculation():
    p,cal,c=case()
    ledger=pd.DataFrame(dict(nav=[1100.,990.],daily_return=[.1,-.1],exposure=[.5,.5],empty_day=[False,False],turnover=[0.,0.],commission=[0.,0.],slippage=[0.,0.]))
    m=metrics(ledger,c)
    assert m['total_return']==pytest.approx(-.01)
    assert m['max_drawdown']==pytest.approx(-.1)
    assert m['annualized_volatility']==pytest.approx(np.sqrt(.02)*np.sqrt(252))
    assert m['sharpe_zero_risk_free']==pytest.approx(0)
    assert m['research_gate_pass']


def test_rotate_old_holdings_earn_execution_day_return():
    p,cal,c=case();c.update(commission_bps=0,slippage_bps=0)
    # 改变第二周排名；第二次成交前仍持有A和C。
    p.loc['2024-01-11':,'B']=[200,210,220,230,240,250,260]
    l,t,s=simulate(p,cal,c)
    previous=l.loc['2024-01-12']
    before=sum(previous['shares_'+name]*p.loc['2024-01-15',name] for name in p)+previous.cash
    assert l.loc['2024-01-15','nav']==pytest.approx(before)
    assert l.loc['2024-01-15','weight_B']==pytest.approx(.5)
    for date,rows in t.groupby('date'):
        assert (rows['date']>rows.signal_date).all()


def test_research_complete_offline(tmp_path,project_root):
    from etf_momentum.research import run
    result=run(project_root/'config/research.json',tmp_path/'experiment')
    assert result['strategy']['full']['empty_sessions']==64
    for file in ['report.html','config.json','environment.json','summary.json','equity.png','drawdown.png','weights.png','trades.png','strategy_ledger.csv']:
        assert (tmp_path/'experiment'/file).stat().st_size>0
    with pytest.raises(FileExistsError):run(project_root/'config/research.json',tmp_path/'experiment')


def test_risk_limits():
    from etf_momentum.risk import check_target,check_account
    for target in [np.array([-.1,1.1]),np.array([.8,.8]),np.array([np.nan,0])]:
        with pytest.raises(ValueError):check_target(target)
    with pytest.raises(ValueError):check_account(-1,np.array([1]),100)
    p,cal,c=case();c['min_average_exposure']=float('nan')
    with pytest.raises(ValueError):simulate(p,cal,c)
