#!/usr/bin/env python3
"""
v2.2.0 线上缺陷回归测试（mock，不联网）：

  1. 标签精确匹配：「迅雷失败」不得被「迅雷」子串误命中；
  2. failed 集合改为冷却：冷却期内跳过，过期后可重试；
  3. 解析失败（meta.error 非空，如 406:E_BT_FILE_NOT_EXIST）与文件过滤失败区分开；
  4. 0 速度清理保护带迅雷系标签的任务；
  5. 凭据异常（XunleiAuthError）不判为解析失败 / 不写失败标签。
"""
import os
import sys
import time
import unittest.mock as mock

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import qbit_to_xunlei as Q
from xunlei_downloader import XunleiDownloader, XunleiAuthError


class FakeQBit:
    """只记录标签操作的假 qBit 客户端"""

    def __init__(self):
        self.removed = []
        self.added = []

    def remove_tag(self, hash_, tag):
        self.removed.append((hash_, tag))

    def add_tag(self, hash_, tag):
        self.added.append((hash_, tag))


class FakeQBitMonitor(FakeQBit):
    """0 速度监控用的假 qBit 客户端"""

    def __init__(self, torrent):
        super().__init__()
        self.torrent = torrent
        self.deleted = []

    def get_torrent(self, hash_):
        return self.torrent

    def delete_torrent(self, hash_, delete_files=False):
        self.deleted.append(hash_)


def mk_dl(tmp_path):
    d = XunleiDownloader(nas_host="127.0.0.1", nas_port=5666, nas_user="u", nas_pass="p",
                         data_dir=str(tmp_path / "xunlei_data"), filter_files=True)
    d.target = "device_id#TEST"
    return d


# ============ 1. 标签精确匹配 ============

def test_has_tag_exact_match():
    assert Q.has_tag("迅雷", Q.TARGET_LABEL) is True
    assert Q.has_tag("迅雷, 电影", Q.TARGET_LABEL) is True
    assert Q.has_tag("迅雷失败,迅雷", Q.TARGET_LABEL) is True
    # 关键：子串不算命中
    assert Q.has_tag("迅雷失败", Q.TARGET_LABEL) is False
    assert Q.has_tag("迅雷解析失败", Q.TARGET_LABEL) is False
    assert Q.has_tag("电影,迅雷失败", Q.TARGET_LABEL) is False
    assert Q.has_tag("", Q.TARGET_LABEL) is False
    assert Q.has_tag(None, Q.TARGET_LABEL) is False


def test_tag_tokens_strips_whitespace():
    assert Q.tag_tokens(" 迅雷 , 电影 ,,4K ") == {"迅雷", "电影", "4K"}
    assert Q.tag_tokens("") == set()
    assert Q.tag_tokens(None) == set()


@pytest.mark.parametrize("tags,expected", [
    ("迅雷", True),
    ("迅雷失败", True),
    ("迅雷解析失败", True),
    ("迅雷异常", True),
    ("电影, 迅雷失败", True),
    ("电影, 4K", False),
    ("", False),
    (None, False),
])
def test_has_xunlei_tag(tags, expected):
    assert Q.has_xunlei_tag(tags) is expected


# ============ 2. 失败冷却 ============

def test_failed_cooldown_config_default():
    assert Q.FAILED_COOLDOWN_MINUTES == 15
    assert Q.FAILED_COOLDOWN == 15 * 60


def test_failed_cooldown_skips_then_expires(monkeypatch):
    monkeypatch.setattr(Q, "FAILED_COOLDOWN", 900)
    failed = {}

    assert Q.in_failed_cooldown(failed, "h1", now=1000) is False
    Q.mark_failed(failed, "h1", now=1000)
    assert failed == {"h1": 1000}

    # 冷却期内 → 跳过
    assert Q.in_failed_cooldown(failed, "h1", now=1000 + 899) is True
    # 冷却过期 → 移除记录，允许重试
    assert Q.in_failed_cooldown(failed, "h1", now=1000 + 900) is False
    assert "h1" not in failed
    assert Q.in_failed_cooldown(failed, "h1", now=1000 + 901) is False


# ============ 3. 失败分类 & 标签 ============

def test_record_failure_tags_by_kind():
    qb = FakeQBit()
    failed = {}
    Q.record_failure(qb, failed, "h_parse", "parse", now=100)
    Q.record_failure(qb, failed, "h_filter", "filter", now=100)
    Q.record_failure(qb, failed, "h_api", "api", now=100)
    Q.record_failure(qb, failed, "h_other", "", now=100)

    assert [t for _, t in qb.added] == ["迅雷解析失败", "迅雷失败", "迅雷失败", "迅雷失败"]
    assert [t for _, t in qb.removed] == [Q.TARGET_LABEL] * 4
    assert set(failed) == {"h_parse", "h_filter", "h_api", "h_other"}


DEAD_RESOURCE = [{
    "id": "P.0", "name": "占位文件", "file_size": 0, "file_count": 1,
    "meta": {"error": "406:E_BT_FILE_NOT_EXIST"},
}]


def test_meta_error_is_parse_failure(tmp_path):
    """死种：parse_url 返回占位文件且 meta.error 非空 → parse 失败（而非过滤失败）"""
    d = mk_dl(tmp_path)
    with mock.patch.object(d, "parse_url",
                           return_value={"list_id": "L", "resources": DEAD_RESOURCE}), \
         mock.patch.object(d, "_api_post") as m_post, \
         mock.patch.object(d, "_resolve_download_dir") as m_dir:
        assert d.add_download("magnet:?xt=urn:btih:dead") is None
        assert d.last_error_kind == "parse"
        m_post.assert_not_called()
        m_dir.assert_not_called()


def test_meta_error_in_nested_resource_is_parse_failure(tmp_path):
    """meta.error 嵌在子目录资源里也要识别"""
    nested = [{
        "id": "T.0", "name": "死种目录", "is_dir": True, "meta": {},
        "dir": {"resources": [
            {"id": "T.0.0", "name": "x.mkv", "file_size": 100, "file_index": 0,
             "meta": {"error": "406:E_BT_FILE_NOT_EXIST", "mime_type": "video/x-matroska"}},
        ]},
    }]
    d = mk_dl(tmp_path)
    with mock.patch.object(d, "parse_url",
                           return_value={"list_id": "L", "resources": nested}), \
         mock.patch.object(d, "_api_post") as m_post:
        assert d.add_download("magnet:?xt=urn:btih:dead") is None
        assert d.last_error_kind == "parse"
        m_post.assert_not_called()


def test_filter_failure_kind(tmp_path):
    """过滤后无合格视频 → filter 失败"""
    only_txt = [{
        "id": "T.0", "name": "docs", "is_dir": True, "meta": {},
        "dir": {"resources": [
            {"id": "T.0.0", "name": "readme.txt", "file_size": 10, "file_index": 0,
             "meta": {"mime_type": "text/plain"}},
        ]},
    }]
    d = mk_dl(tmp_path)
    with mock.patch.object(d, "parse_url",
                           return_value={"list_id": "L", "resources": only_txt}), \
         mock.patch.object(d, "_api_post") as m_post:
        assert d.add_download("magnet:?xt=urn:btih:x") is None
        assert d.last_error_kind == "filter"
        m_post.assert_not_called()


def test_parse_url_none_is_parse_failure(tmp_path):
    d = mk_dl(tmp_path)
    with mock.patch.object(d, "parse_url", return_value=None):
        assert d.add_download("magnet:?xt=urn:btih:x") is None
        assert d.last_error_kind == "parse"


def test_last_error_kind_reset_on_success(tmp_path):
    ok = [{
        "id": "T.0", "name": "ok", "is_dir": True, "meta": {},
        "dir": {"resources": [
            {"id": "T.0.0", "name": "a.mkv", "file_size": 10 ** 9, "file_index": 0,
             "meta": {"mime_type": "video/x-matroska"}},
        ]},
    }]
    d = mk_dl(tmp_path)
    d.last_error_kind = "parse"  # 上一次失败的残留
    with mock.patch.object(d, "parse_url",
                           return_value={"list_id": "L", "resources": ok}), \
         mock.patch.object(d, "_resolve_download_dir", return_value=("", "")), \
         mock.patch.object(d, "_api_post", return_value={"task": {"id": "NEW"}}):
        assert d.add_download("magnet:?xt=urn:btih:x") == "NEW"
        assert d.last_error_kind == ""


# ============ 5. 凭据异常不误判 ============

def test_auth_error_propagates_from_parse_url(tmp_path):
    d = mk_dl(tmp_path)
    with mock.patch.object(d, "_api_post", side_effect=XunleiAuthError("pan_auth 失效")):
        with pytest.raises(XunleiAuthError):
            d.parse_url("magnet:?xt=urn:btih:x")


def test_auth_error_from_add_download_not_marked_parse(tmp_path):
    d = mk_dl(tmp_path)
    with mock.patch.object(d, "_api_post", side_effect=XunleiAuthError("pan_auth 失效")):
        with pytest.raises(XunleiAuthError):
            d.add_download("magnet:?xt=urn:btih:x")
    assert d.last_error_kind == ""


def test_auth_error_from_create_task_propagates(tmp_path):
    ok = [{
        "id": "T.0", "name": "ok", "is_dir": True, "meta": {},
        "dir": {"resources": [
            {"id": "T.0.0", "name": "a.mkv", "file_size": 10 ** 9, "file_index": 0,
             "meta": {"mime_type": "video/x-matroska"}},
        ]},
    }]
    d = mk_dl(tmp_path)
    with mock.patch.object(d, "parse_url",
                           return_value={"list_id": "L", "resources": ok}), \
         mock.patch.object(d, "_resolve_download_dir", return_value=("", "")), \
         mock.patch.object(d, "_api_post", side_effect=XunleiAuthError("pan_auth 失效")):
        with pytest.raises(XunleiAuthError):
            d.add_download("magnet:?xt=urn:btih:x")
    assert d.last_error_kind == ""


# ============ 4. 0 速度清理保护 ============

def _stale_monitor():
    mon = Q.ZeroSpeedMonitor(timeout_seconds=60)
    mon.tracking["qbit:H1"] = {
        "first_zero": time.time() - 99999, "type": "qbit", "hash": "H1", "name": "n",
    }
    return mon


def _torrent(tags):
    return {"hash": "H1", "name": "n", "state": "stalledDL", "dlspeed": 0, "tags": tags}


@pytest.mark.parametrize("tags", ["迅雷", "迅雷失败", "迅雷解析失败", "迅雷异常", "电影, 迅雷失败"])
def test_zero_speed_protects_xunlei_tagged(tags):
    mon = _stale_monitor()
    qb = FakeQBitMonitor(_torrent(tags))
    assert mon.check_qbit(qb, "H1", "n") is False
    assert qb.deleted == []                       # 不删任务
    assert "qbit:H1" not in mon.tracking          # 残留计时被清掉


def test_zero_speed_still_deletes_untagged():
    mon = _stale_monitor()
    qb = FakeQBitMonitor(_torrent("电影, 4K"))
    assert mon.check_qbit(qb, "H1", "n") is True
    assert qb.deleted == ["H1"]
    assert "qbit:H1" not in mon.tracking


def test_zero_speed_untagged_metaDL_still_deletes():
    mon = _stale_monitor()
    t = _torrent("电影")
    t["state"] = "metaDL"
    qb = FakeQBitMonitor(t)
    assert mon.check_qbit(qb, "H1", "n") is True
    assert qb.deleted == ["H1"]
