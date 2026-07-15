"""发布版本元数据一致性测试。"""

import re
from pathlib import Path

import yaoniu_fund

DIRECT_RUNTIME_DEPENDENCIES = {
    "akshare==1.18.64",
    "numpy==2.0.2",
    "openpyxl==3.1.5",
    "pandas==2.3.3",
    "plotly==6.8.0",
    "requests==2.32.5",
    "streamlit==1.50.0",
}


def test_release_version_is_consistent_across_primary_metadata():
    """在准备发布时，包版本与全部主版本文档入口必须完全一致。"""
    # Arrange
    expected = yaoniu_fund.__version__
    pyproject = Path("pyproject.toml").read_text(encoding="utf-8")
    readme = Path("README.md").read_text(encoding="utf-8")
    guide = Path("docs/使用指南.md").read_text(encoding="utf-8")
    release_guide = Path("发布包使用说明.md").read_text(encoding="utf-8")
    prd = Path("docs/PRD.md").read_text(encoding="utf-8")
    product = Path("PRODUCT.md").read_text(encoding="utf-8")
    upgrade_notes = Path("docs/版本升级说明.md").read_text(encoding="utf-8")

    # Act
    matched = re.search(r'^version = "([^"]+)"$', pyproject, re.MULTILINE)
    product_current_line = product.split("## Current Line", 1)[1].split("## ", 1)[0].strip()
    prd_current_versions = re.findall(r"\*\*v([0-9.]+)（当前主线）\*\*", prd)
    upgrade_current_versions = re.findall(r"\*\*v([0-9.]+)[^*]*（当前）\*\*", upgrade_notes)

    # Assert
    assert matched is not None
    assert matched.group(1) == expected
    assert f"当前主线版本：**v{expected}" in readme
    assert f"当前主线：**v{expected}" in guide
    assert f"**v{expected}（当前主线）**" in release_guide
    assert prd_current_versions == [expected]
    assert prd.count(f"| v{expected} |") >= 2
    assert product_current_line.startswith(f"- **v{expected} ")
    assert upgrade_current_versions == [expected]
    assert f"## v{expected} - " in upgrade_notes


def test_project_metadata_declares_direct_runtime_dependencies():
    """正式包元数据必须声明源码直接导入的全部第三方运行依赖。"""
    # Arrange
    pyproject = Path("pyproject.toml").read_text(encoding="utf-8")
    requirements = Path("requirements.txt").read_text(encoding="utf-8").splitlines()

    # Act
    matched = re.search(r"dependencies = \[(.*?)\]\n\n", pyproject, re.DOTALL)
    declared = set(re.findall(r'"([^"]+)"', matched.group(1))) if matched else set()
    pinned_requirements = {line.strip() for line in requirements if line.strip() and not line.startswith("#")}

    # Assert
    assert matched is not None
    assert declared == DIRECT_RUNTIME_DEPENDENCIES
    assert DIRECT_RUNTIME_DEPENDENCIES <= pinned_requirements


def test_open_source_release_declares_mit_license_and_public_guides():
    """在准备开源发布时，许可证、包元数据与贡献入口必须完整一致。"""
    # Arrange
    pyproject = Path("pyproject.toml").read_text(encoding="utf-8")
    license_text = Path("LICENSE").read_text(encoding="utf-8")
    readme = Path("README.md").read_text(encoding="utf-8")

    # Act
    public_guides = [Path("CONTRIBUTING.md"), Path("SECURITY.md")]

    # Assert
    assert 'license = {file = "LICENSE"}' in pyproject
    assert '"License :: OSI Approved :: MIT License"' in pyproject
    assert license_text.startswith("MIT License\n")
    assert "Permission is hereby granted, free of charge" in license_text
    assert all(path.is_file() and path.read_text(encoding="utf-8").strip() for path in public_guides)
    assert "[CONTRIBUTING.md](CONTRIBUTING.md)" in readme
    assert "[SECURITY.md](SECURITY.md)" in readme
    assert "[MIT License](LICENSE)" in readme
