"""固定数据路径的单元测试。"""

from pathlib import Path

from yaoniu_fund.infrastructure.storage.paths import DATA_DIR, resolve_data_dir, resolve_data_path


def test_simple_json_path_is_independent_from_working_directory(tmp_path, monkeypatch):
    """在不同工作目录解析同一账本时，应指向固定 data 目录。"""
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()

    monkeypatch.chdir(first)
    first_path = resolve_data_path("portfolio.json")

    monkeypatch.chdir(second)
    second_path = resolve_data_path("portfolio.json")

    assert first_path == second_path == DATA_DIR / "portfolio.json"


def test_explicit_paths_remain_explicit(tmp_path, monkeypatch):
    """绝对路径和带目录的相对路径不应被重定向到默认 data。"""
    monkeypatch.chdir(tmp_path)
    absolute = tmp_path / "absolute.json"

    assert resolve_data_path(absolute) == absolute.resolve()
    assert resolve_data_path("fixtures/sample.json") == (tmp_path / "fixtures/sample.json").resolve()
    assert resolve_data_dir(tmp_path) == Path(tmp_path).resolve()
