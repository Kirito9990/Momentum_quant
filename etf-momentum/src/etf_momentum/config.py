"""集中读取当前阶段使用的数据配置；planned_* 留待后续阶段实现。"""

import json
import math
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class DataConfig:
    expected_symbols: tuple[str, ...]
    min_rows: int
    large_move_threshold: float

    def __post_init__(self) -> None:
        symbols = self.expected_symbols
        if (
            not isinstance(symbols, tuple)
            or not symbols
            or any(not isinstance(s, str) or not s or s.strip() != s or s == "date" for s in symbols)
            or len(set(symbols)) != len(symbols)
        ):
            raise ValueError("expected_symbols 必须是非空、无重复、无首尾空格的名称元组，不能含 date")
        if type(self.min_rows) is not int or self.min_rows < 1:
            raise ValueError("min_rows 必须为正整数")
        threshold = self.large_move_threshold
        if (
            type(threshold) not in (int, float)
            or not math.isfinite(threshold)
            or threshold <= 0
        ):
            raise ValueError("large_move_threshold 必须为有限正数，例如 0.5 表示 50%")


def load_data_config(path: str | Path) -> DataConfig:
    """读取 JSON 的 data 段；不执行或宣称已验证未来的策略参数。"""
    with Path(path).open(encoding="utf-8") as handle:
        document = json.load(handle)
    if not isinstance(document, dict) or not isinstance(document.get("data"), dict):
        raise ValueError("配置必须含 data 对象")
    values = document["data"].copy()
    required = {"expected_symbols", "min_rows", "large_move_threshold"}
    if set(values) != required:
        raise ValueError(f"data 配置项必须恰好为 {sorted(required)}")
    if not isinstance(values["expected_symbols"], list):
        raise ValueError("JSON 中 expected_symbols 必须是数组")
    values["expected_symbols"] = tuple(values["expected_symbols"])
    return DataConfig(**values)
