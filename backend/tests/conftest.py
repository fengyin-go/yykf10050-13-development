"""Pytest 全局隔离：每个测试进程使用独立 SQLite 数据库。"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

_TEST_DB = Path(tempfile.mkdtemp(prefix="contract-review-pytest-")) / "workbench.sqlite3"
os.environ.setdefault("WORKBENCH_DB", str(_TEST_DB))
