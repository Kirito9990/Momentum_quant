from dataclasses import replace

import numpy as np
import pandas as pd
import pytest
from pandas.testing import assert_frame_equal

from etf_momentum.config import load_data_config
from etf_momentum.data import PriceDataError, load_prices_csv


HEADER = "date,SYNTH_A,SYNTH_B\n"
VALID = HEADER + "2024-01-02,100,200\n2024-01-03,110,180\n"


def test_known_prices_and_adjacent_returns(csv_file, data_config):
    result = load_prices_csv(csv_file(VALID), data_config)
    expected = pd.DataFrame(
        {"SYNTH_A": [100.0, 110.0], "SYNTH_B": [200.0, 180.0]},
        index=pd.DatetimeIndex(["2024-01-02", "2024-01-03"], name="date"),
    )
    assert_frame_equal(result.prices, expected)
    np.testing.assert_allclose(result.prices.pct_change(fill_method=None).iloc[1], [0.1, -0.1])
    assert result.large_moves.empty
    assert list(result.large_moves.columns) == ["date", "symbol", "simple_return"]


@pytest.mark.parametrize("text,message", [
    ("", "CSV 为空"),
    (HEADER, "观测数不足"),
    ("day,SYNTH_A,SYNTH_B\n2024-01-02,100,200\n", "第一列"),
    ("date,SYNTH_A,SYNTH_A\n2024-01-02,100,200\n", "列名重复"),
    ("date, SYNTH_A,SYNTH_B\n2024-01-02,100,200\n", "列名"),
    ("date,SYNTH_A,\n2024-01-02,100,200\n", "列名"),
    ("date,SYNTH_A\n2024-01-02,100\n", "资产列不匹配"),
    ("date,SYNTH_A,SYNTH_B,EXTRA\n2024-01-02,100,200,300\n", "资产列不匹配"),
    (HEADER + "2024-01-02,100\n", "列数"),
    (HEADER + "2024-01-02,100,200,300\n", "列数"),
    (VALID + "\n", "空行"),
    (HEADER + '2024-01-02,"100,200\n', "语法"),
    (HEADER + "2024-01-02,100,200\n2024-01-02,101,201\n", "日期重复"),
    (HEADER + "2024-01-03,100,200\n2024-01-02,101,201\n", "严格递增"),
    (HEADER + "2024-02-30,100,200\n", "日期无效"),
    (HEADER + "2024-1-2,100,200\n", "YYYY-MM-DD"),
    (HEADER + "02/01/2024,100,200\n", "YYYY-MM-DD"),
    (HEADER + "2024-01-02T16:00:00,100,200\n", "YYYY-MM-DD"),
    (HEADER + ",100,200\n", "日期"),
    (HEADER + "2024-01-02,,200\n", "缺失"),
    (HEADER + "2024-01-02,   ,200\n", "缺失"),
    (HEADER + "2024-01-02,NA,200\n", "数值"),
    (HEADER + "2024-01-02,NaN,200\n", "数值"),
    (HEADER + "2024-01-02,abc,200\n", "数值"),
    (HEADER + "2024-01-02,inf,200\n", "有限"),
    (HEADER + "2024-01-02,-inf,200\n", "有限"),
    (HEADER + "2024-01-02,0,200\n", "大于零"),
    (HEADER + "2024-01-02,-1,200\n", "大于零"),
    (HEADER + "2024-01-02,1e-300,200\n2024-01-03,1e300,200\n", "溢出"),
])
def test_reject_invalid_input(csv_file, data_config, text, message):
    with pytest.raises(PriceDataError, match=message):
        load_prices_csv(csv_file(text), data_config)


def test_missing_file_is_explicit(tmp_path, data_config):
    with pytest.raises(FileNotFoundError):
        load_prices_csv(tmp_path / "absent.csv", data_config)


def test_invalid_utf8(tmp_path, data_config):
    path = tmp_path / "bad.csv"
    path.write_bytes(b"\xff\xfe")
    with pytest.raises(PriceDataError, match="编码"):
        load_prices_csv(path, data_config)


def test_min_rows_is_configurable(csv_file, data_config):
    with pytest.raises(PriceDataError, match="观测数不足"):
        load_prices_csv(csv_file(VALID), replace(data_config, min_rows=3))


def test_one_row_has_no_return(csv_file, data_config):
    result = load_prices_csv(csv_file(HEADER + "2024-01-02,100,200\n"), data_config)
    assert len(result.prices) == 1
    assert result.large_moves.empty


def test_calendar_gap_is_preserved_without_invented_rows(csv_file, data_config):
    text = HEADER + "2024-01-05,100,200\n2024-01-09,110,180\n"
    result = load_prices_csv(csv_file(text), data_config)
    assert len(result.prices) == 2
    assert result.prices.index.strftime("%Y-%m-%d").tolist() == ["2024-01-05", "2024-01-09"]


def test_bom_and_column_order(csv_file, data_config):
    result = load_prices_csv(csv_file("\ufeffdate,SYNTH_B,SYNTH_A\n2024-01-02,200,100\n"), data_config)
    assert list(result.prices.columns) == ["SYNTH_A", "SYNTH_B"]
    assert result.prices.iloc[0].tolist() == [100.0, 200.0]


def test_large_moves_are_reported_not_clipped(csv_file, data_config):
    text = HEADER + "2024-01-02,100,200\n2024-01-03,160,80\n"
    result = load_prices_csv(csv_file(text), data_config)
    assert result.prices.iloc[-1].tolist() == [160.0, 80.0]
    assert result.large_moves["symbol"].tolist() == ["SYNTH_A", "SYNTH_B"]
    np.testing.assert_allclose(result.large_moves["simple_return"], [0.6, -0.6])
    assert (result.large_moves["date"] == pd.Timestamp("2024-01-03")).all()


def test_threshold_is_strict_and_configurable(csv_file, data_config):
    path = csv_file(HEADER + "2024-01-02,100,200\n2024-01-03,150,100\n")
    assert load_prices_csv(path, data_config).large_moves.empty
    assert len(load_prices_csv(path, replace(data_config, large_move_threshold=0.49)).large_moves) == 2


def test_repeated_reads_are_identical_and_do_not_edit_file(csv_file, data_config):
    path = csv_file(VALID)
    original = path.read_bytes()
    first = load_prices_csv(path, data_config)
    second = load_prices_csv(path, data_config)
    assert_frame_equal(first.prices, second.prices)
    assert_frame_equal(first.large_moves, second.large_moves)
    assert path.read_bytes() == original
    first.prices.iloc[0, 0] = 999
    assert second.prices.iloc[0, 0] == 100


def test_future_changes_do_not_change_prefix(csv_file, data_config):
    prefix = load_prices_csv(csv_file(VALID), data_config)
    for future in ["2024-01-04,120,190\n", "2024-01-04,900,20\n"]:
        full = load_prices_csv(csv_file(VALID + future), data_config)
        assert_frame_equal(full.prices.iloc[:2], prefix.prices)
        earlier_moves = full.large_moves[full.large_moves["date"] <= prefix.prices.index[-1]]
        assert_frame_equal(earlier_moves.reset_index(drop=True), prefix.large_moves)


def test_future_observation_cannot_fill_past_missing_value(csv_file, data_config):
    text = HEADER + "2024-01-02,,200\n2024-01-03,110,180\n"
    with pytest.raises(PriceDataError, match="缺失"):
        load_prices_csv(csv_file(text), data_config)


def test_committed_fixture_matches_documented_formula(project_root):
    config = load_data_config(project_root / "config/research.json")
    loaded = load_prices_csv(project_root / "data/synthetic_prices.csv", config)
    t = np.arange(90)
    expected = np.column_stack([(10000 + 25 * t) / 100, (20000 - 10 * t) / 100, (15000 + 20 * (t % 10)) / 100])
    np.testing.assert_allclose(loaded.prices.to_numpy(), expected, rtol=0, atol=1e-12)
    assert loaded.prices.index[0] == pd.Timestamp("2024-01-02")
    assert loaded.prices.index[-1] == pd.Timestamp("2024-05-06")
    assert loaded.large_moves.empty
