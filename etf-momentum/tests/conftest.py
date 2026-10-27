from pathlib import Path

import pytest

from etf_momentum.config import DataConfig


@pytest.fixture
def project_root():
    return Path(__file__).resolve().parents[1]


@pytest.fixture
def data_config():
    return DataConfig(expected_symbols=("SYNTH_A", "SYNTH_B"), min_rows=1, large_move_threshold=0.5)


@pytest.fixture
def csv_file(tmp_path):
    def write(text):
        path = tmp_path / "prices.csv"
        path.write_text(text, encoding="utf-8")
        return path

    return write
