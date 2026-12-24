#!/usr/bin/env python3
"""
pytest 公共准备：

1. 为 qbit_to_xunlei 提供一份最小配置（该模块在 import 时就会读 CONFIG_PATH）；
2. 忽略两个「脚本式」历史测试文件 —— 它们在模块顶层直接执行并 sys.exit，
   pytest 收集时会 INTERNALERROR，改由 tests/test_legacy_scripts.py 以子进程运行。
"""
import os
import tempfile

collect_ignore = ["test_api_add_download.py", "test_concurrency_queue.py"]

_MIN_CONFIG = """[qbittorrent]
QB_HOST = http://127.0.0.1:1
QB_USER = u
QB_PASS = p

[nas]
NAS_HOST = 127.0.0.1
NAS_PORT = 5666
NAS_USER = u
NAS_PASS = p

[general]
TARGET_LABEL = 迅雷
MAX_CONCURRENT_TASKS = 3
QUEUE_POLL_INTERVAL = 1
QUEUE_MAX_WAIT_MINUTES = 1
FAILED_COOLDOWN_MINUTES = 15
"""

_cfg_path = os.path.join(tempfile.mkdtemp(prefix="q2x-test-"), "config.ini")
with open(_cfg_path, "w", encoding="utf-8") as f:
    f.write(_MIN_CONFIG)
os.environ["CONFIG_PATH"] = _cfg_path
