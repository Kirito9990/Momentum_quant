import json
from dataclasses import replace

import pytest

from etf_momentum.config import load_data_config


def test_central_config(project_root):
    config = load_data_config(project_root / "config/research.json")
    assert config.expected_symbols == ("SYNTH_A", "SYNTH_B", "SYNTH_C")
    assert config.min_rows == 1
    assert config.large_move_threshold == 0.5


@pytest.mark.parametrize("changes", [
    {"expected_symbols": ()},
    {"expected_symbols": ("A", "A")},
    {"expected_symbols": (" A",)},
    {"expected_symbols": ("",)},
    {"expected_symbols": ("date",)},
    {"expected_symbols": (12,)},
    {"expected_symbols": "AB"},
    {"min_rows": 0},
    {"min_rows": -1},
    {"min_rows": 1.5},
    {"min_rows": True},
    {"large_move_threshold": 0},
    {"large_move_threshold": -0.1},
    {"large_move_threshold": float("nan")},
    {"large_move_threshold": float("inf")},
    {"large_move_threshold": True},
    {"large_move_threshold": "0.5"},
])
def test_invalid_data_config(data_config, changes):
    with pytest.raises(ValueError):
        replace(data_config, **changes)


@pytest.mark.parametrize("document", [
    [], {}, {"data": []}, {"data": {}},
    {"data": {"expected_symbols": "A", "min_rows": 1, "large_move_threshold": 0.5}},
    {"data": {"expected_symbols": ["A"], "min_rows": 1, "large_move_threshold": 0.5, "typo": 1}},
])
def test_invalid_json_structure(tmp_path, document):
    path = tmp_path / "config.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ValueError):
        load_data_config(path)
