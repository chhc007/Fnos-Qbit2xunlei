#!/usr/bin/env python3
"""
以子进程运行两个历史「脚本式」测试（tests/conftest.py 中已把它们从 pytest
收集中排除）。这样 `pytest tests/` 能覆盖全部测试且不会 INTERNALERROR。
"""
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))


@pytest.mark.parametrize("script", ["test_api_add_download.py", "test_concurrency_queue.py"])
def test_legacy_script(script):
    path = os.path.join(HERE, script)
    r = subprocess.run([sys.executable, path], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, f"{script} 失败\nSTDOUT:\n{r.stdout[-2000:]}\nSTDERR:\n{r.stderr[-2000:]}"
