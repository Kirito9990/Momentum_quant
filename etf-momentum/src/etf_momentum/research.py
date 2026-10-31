"""可复现研究入口：固定配置、输入哈希、样本划分、账本与HTML报告。"""
import argparse
import html
import importlib.metadata
import json
from datetime import datetime, timezone
from pathlib import Path
import shutil

import numpy as np
import pandas as pd

from .backtest import simulate, metrics
from .config import load_data_config
from .data import load_prices_csv
from .market import digest


def segment_metrics(frame,cfg):
    adjusted = dict(cfg)
    adjusted['initial_cash'] = float(frame.nav.iloc[0]/(1+frame.daily_return.iloc[0]))
    return metrics(frame,adjusted)


def run(config_path, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    path=Path(config_path).resolve()
    doc=json.loads(path.read_text(encoding='utf-8'));cfg=doc['simulation']; exp=doc['experiment']
    root=path.parent.parent
    prices_path=root/cfg['prices_file'];calendar_path=root/cfg['calendar_file']
    loaded=load_prices_csv(prices_path,load_data_config(path))
    if not loaded.large_moves.empty:
        raise ValueError('大幅价格变动须人工复核，研究已停止')
    calendar=pd.DatetimeIndex(pd.to_datetime(pd.read_csv(calendar_path)['date'],format='%Y-%m-%d'))
    out=Path(output).resolve();out.mkdir(parents=True,exist_ok=False)
    (out/'config.json').write_text(json.dumps(doc,ensure_ascii=False,indent=2),encoding='utf-8')
    inputs={'prices':digest(prices_path),'calendar':digest(calendar_path)}
    if exp.get('data_metadata'):
        meta=root/exp['data_metadata']
        metadata=json.loads(meta.read_text(encoding='utf-8'))
        if metadata['sha256']['prices.csv'] != inputs['prices'] or metadata['sha256']['calendar.csv'] != inputs['calendar']:
            raise ValueError('数据哈希与来源记录不一致')
        shutil.copyfile(meta,out/'data_metadata.json')
    version={p:importlib.metadata.version(p) for p in ['numpy','pandas','matplotlib','yfinance','exchange-calendars','pytest']}
    (out/'environment.json').write_text(json.dumps(dict(utc=datetime.now(timezone.utc).isoformat(),versions=version,input_sha256=inputs,source_sha256={f.name:digest(f) for f in Path(__file__).parent.glob('*.py')}),indent=2),encoding='utf-8')
    summary={};frames={}
    modes=['strategy','equal_weight']+(['spy_buy_hold'] if 'SPY' in loaded.prices else [])
    for mode in modes:
        ledger,trades,signals=simulate(loaded.prices,calendar,cfg,mode)
        frames[mode]=ledger
        ledger.to_csv(out/f'{mode}_ledger.csv')
        trades.to_csv(out/f'{mode}_trades.csv',index=False)
        if not signals.empty:
            signals['status']=np.where(signals.execution_date<=pd.Timestamp(cfg['evaluation_end']),'executed','pending')
        signals.to_csv(out/f'{mode}_signals.csv',index=False)
        cut=pd.Timestamp(exp['holdout_start'])
        summary[mode]={'full':metrics(ledger,cfg)}
        for name,mask in [('in_sample',ledger.index<cut),('holdout',ledger.index>=cut)]:
            section=ledger.loc[mask]
            summary[mode][name]=segment_metrics(section,cfg) if len(section) else None
    (out/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    label='SYNTHETIC: NOT MARKET PERFORMANCE' if exp['synthetic'] else 'Historical adjusted-price research; not live performance'
    for chart in ['equity','drawdown','weights','trades']:
        fig,ax=plt.subplots(figsize=(10,4))
        if chart in ['equity','drawdown']:
            for mode,frame in frames.items():
                values=frame.nav/cfg['initial_cash']
                if chart=='drawdown':
                    values=values/np.maximum.accumulate(np.r_[1,values])[1:]-1
                ax.plot(frame.index,values,label=mode)
        elif chart=='weights':
            cols=[c for c in frames['strategy'] if c.startswith('weight_')]
            frame=frames['strategy'];ax.stackplot(frame.index,*[frame[c] for c in cols],labels=[c[7:] for c in cols]);ax.set_ylim(0,1.02)
        else:
            ax.bar(frames['strategy'].index,frames['strategy'].turnover,label='gross traded / previous NAV')
        ax.set_title(label+'\n'+chart);ax.legend();fig.tight_layout();fig.savefig(out/f'{chart}.png');plt.close(fig)
    table=pd.DataFrame({mode:values['full'] for mode,values in summary.items()}).T
    body=f'<h1>{html.escape(exp["label"])}</h1><p>{html.escape(label)}</p>'
    body+='<p>官方资格未评估。研究门槛包含所有评估日；持仓率和换手率采用本项目定义。复权单位允许碎股，费用为教学假设。末日不强制平仓；留出区间继承此前持仓，不重新优化。</p>'
    body+=table.to_html(escape=True)
    for chart in ['equity','drawdown','weights','trades']:
        body+=f'<img width="900" src="{chart}.png" alt="{chart}">'
    body+='<p>CSV：strategy_ledger、strategy_trades、strategy_signals；summary.json 包含完整/样本内/留出区间指标。全部基准使用共同就绪时间、成交延迟、成本及样本。</p>'
    (out/'report.html').write_text('<!doctype html><meta charset="utf-8"><title>ETF Research</title><style>body{font-family:system-ui;margin:32px}table{border-collapse:collapse}td,th{padding:8px;border:1px solid #ddd}img{max-width:100%}</style>'+body,encoding='utf-8')
    print(table[['total_return','max_drawdown','average_exposure','empty_sessions','research_gate_pass']].to_string())
    print(f'报告：{out / "report.html"}')
    return summary


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--config',default='config/research.json')
    parser.add_argument('--output',default='reports/generated/'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f'))
    args=parser.parse_args()
    run(args.config,args.output)
