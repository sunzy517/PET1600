# -*- coding: utf-8 -*-
"""事件日志（F5）：JSONL 轮转文件 + 内存环形缓冲供日志页。"""
from __future__ import annotations

import json
import threading
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Deque, List, Optional

# 事件类型常量
WRITE_REQ = "WRITE_REQ"
WRITE_OK = "WRITE_OK"
WRITE_FAIL = "WRITE_FAIL"
READBACK_MISMATCH = "READBACK_MISMATCH"
CMD_CONFIRMED = "CMD_CONFIRMED"
CMD_TIMEOUT = "CMD_TIMEOUT"
CONN_LOST = "CONN_LOST"
CONN_RESTORED = "CONN_RESTORED"
POLL_ERROR = "POLL_ERROR"
STATE_CHANGE = "STATE_CHANGE"
EXT_WRITE_SUSPECT = "EXT_WRITE_SUSPECT"
CONFIG_ERROR = "CONFIG_ERROR"
APP_START = "APP_START"
APP_EXIT = "APP_EXIT"
SIM_FAULT = "SIM_FAULT"

KIND_LABELS = {
    WRITE_REQ: "写入请求",
    WRITE_OK: "写入成功",
    WRITE_FAIL: "写入失败",
    READBACK_MISMATCH: "回读不一致",
    CMD_CONFIRMED: "命令确认",
    CMD_TIMEOUT: "命令超时",
    CONN_LOST: "通讯中断",
    CONN_RESTORED: "通讯恢复",
    POLL_ERROR: "变量读取失败",
    STATE_CHANGE: "状态变化",
    EXT_WRITE_SUSPECT: "外部改写",
    CONFIG_ERROR: "配置错误",
    APP_START: "程序启动",
    APP_EXIT: "程序退出",
    SIM_FAULT: "仿真故障",
}


def kind_label(kind: str) -> str:
    return KIND_LABELS.get(kind, kind)


class EventLog:
    def __init__(self, log_dir: Path, ring_size: int = 500,
                 max_file_mb: int = 10, keep_files: int = 10):
        self._dir = Path(log_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._ring: Deque[dict] = deque(maxlen=ring_size)
        self._lock = threading.Lock()
        self._max_bytes = max_file_mb * 1024 * 1024
        self._keep = keep_files
        self._fh = None
        self._open_today()

    def _open_today(self):
        name = "hmi_%s.jsonl" % datetime.now().strftime("%Y%m%d")
        self._path = self._dir / name
        self._fh = open(self._path, "a", encoding="utf-8")
        self._rotate_if_needed()

    def _rotate_if_needed(self):
        try:
            if self._path.stat().st_size >= self._max_bytes:
                self._fh.close()
                stamp = datetime.now().strftime("%H%M%S")
                self._path.rename(self._path.with_suffix(".%s.jsonl" % stamp))
                files = sorted(self._dir.glob("hmi_*.jsonl"))
                for old in files[:-self._keep]:
                    old.unlink(missing_ok=True)
                self._open_today()
        except OSError:
            pass

    def ev(self, kind: str, ch: Optional[int] = None, sem: str = "",
           old=None, new=None, detail: str = ""):
        rec = {
            "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
            "kind": kind,
            "ch": ch,
            "sem": sem,
            "old": old,
            "new": new,
            "detail": detail,
        }
        with self._lock:
            self._ring.append(rec)
            try:
                if self._fh is None or self._path.name != (
                        "hmi_%s.jsonl" % datetime.now().strftime("%Y%m%d")):
                    if self._fh:
                        self._fh.close()
                    self._open_today()
                self._fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                self._fh.flush()
                self._rotate_if_needed()
            except OSError:
                pass
        return rec

    def recent(self, limit: int = 500) -> List[dict]:
        with self._lock:
            return list(self._ring)[-limit:]

    def close(self):
        with self._lock:
            if self._fh:
                self._fh.close()
                self._fh = None