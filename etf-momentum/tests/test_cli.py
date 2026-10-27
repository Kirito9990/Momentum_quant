import os
import subprocess
import sys


def run_cli(root, path):
    return subprocess.run(
        [sys.executable, "-m", "etf_momentum", str(path), "--config", str(root / "config/research.json")],
        env={**os.environ, "PYTHONPATH": str(root / "src")},
        capture_output=True, text=True, check=False,
    )


def test_cli_success(project_root):
    result = run_cli(project_root, project_root / "data/synthetic_prices.csv")
    assert result.returncode == 0
    assert "90 行，3 个资产" in result.stdout
    assert "未评估策略收益或比赛约束" in result.stdout


def test_cli_missing_file(project_root, tmp_path):
    result = run_cli(project_root, tmp_path / "absent.csv")
    assert result.returncode == 2
    assert "数据检查失败" in result.stderr
