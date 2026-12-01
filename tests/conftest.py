"""在临时项目中运行测试，避免窗口配置和阅读缓存写入用户的 PaperDesk。"""

import pytest

from litmgr.core import config


@pytest.fixture(autouse=True)
def temporary_project(tmp_path, monkeypatch):
    """模拟源码的位置，让文献库与运行数据都使用本次测试的临时目录。"""
    monkeypatch.setattr(config, "__file__", str(tmp_path / "litmgr" / "core" / "config.py"))
