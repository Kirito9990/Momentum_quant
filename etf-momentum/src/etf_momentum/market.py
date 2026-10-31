"""公共历史行情适配器：保留源响应，不填补或删除异常价格。"""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from .config import DataConfig
from .data import load_prices_csv


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def prepare(config_path):
    import exchange_calendars as xcals
    import yfinance as yf
    config_path = Path(config_path)
    doc = json.loads(config_path.read_text(encoding='utf-8'))
    source = doc['market']
    root = config_path.resolve().parent.parent
    output = root / source['directory']
    output.mkdir(parents=True, exist_ok=False)
    yf.set_tz_cache_location(str(output/'cache'))
    symbols = doc['data']['expected_symbols']
    frames = {}
    for symbol in symbols:
        raw = yf.Ticker(symbol).history(start=source['start'], end=source['end_exclusive'],
                 auto_adjust=False, actions=True, repair=False, raise_errors=True)
        if raw.empty or 'Adj Close' not in raw:
            raise ValueError(f'{symbol} 没有可用复权数据')
        raw.to_csv(output/f'{symbol}_source.csv')
        # Yahoo 日期按美国市场日期解释，只移除时区，不变更日期。
        series = raw['Adj Close'].copy()
        series.index = series.index.tz_localize(None).normalize()
        frames[symbol] = series
    prices = pd.DataFrame(frames)
    prices.index.name = 'date'
    prices.to_csv(output/'prices.csv', date_format='%Y-%m-%d')
    load_prices_csv(output/'prices.csv', DataConfig(tuple(symbols),1,doc['data']['large_move_threshold']))
    cal = xcals.get_calendar('XNYS', start=source['start'], end=source['calendar_end'])
    sessions = cal.sessions.tz_localize(None) if cal.sessions.tz is not None else cal.sessions
    pd.DataFrame({'date':sessions.strftime('%Y-%m-%d')}).to_csv(output/'calendar.csv',index=False)
    expected = sessions[(sessions>=pd.Timestamp(source['start'])) & (sessions<pd.Timestamp(source['end_exclusive']))]
    if not prices.index.equals(expected):
        raise ValueError('行情与 XNYS 日历不一致：请人工复核，禁止自动删日/补值')
    metadata = dict(provider='Yahoo Finance via yfinance',downloaded_utc=datetime.now(timezone.utc).isoformat(),
                    price_basis='vendor adjusted close: dividend/split adjusted research units; not executable shares',
                    symbols=symbols, source_settings=source,sha256={p.name:digest(p) for p in output.glob('*.csv')})
    (output/'metadata.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2),encoding='utf-8')
    print(f'已保存 {len(prices)} 行公开历史价格至 {output}')


if __name__ == '__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--config',default='config/market.json')
    prepare(parser.parse_args().config)
