# -*- coding: utf-8 -*-
"""AB ControlLogix/CompactLogix/Micro800 驱动适配（pycomm3，自动多标签打包）。"""
from __future__ import annotations

from typing import Any, List

from .driver_base import ErrKind, ProtocolDriver, ReadResult, WriteResult, classify


class AbDriver(ProtocolDriver):
    name = "ab"

    def __init__(self, ip: str, slot: int = 0, port: int = 44818, timeout_ms: int = 1000):
        self._path = "%s/%d" % (ip, slot) if slot else ip
        self._timeout = timeout_ms / 1000.0
        self._plc = None

    def connect(self) -> None:
        from pycomm3 import LogixDriver              # 延迟导入
        self._plc = LogixDriver(self._path, timeout=self._timeout)
        self._plc.open()

    def close(self) -> None:
        try:
            if self._plc is not None:
                self._plc.close()
        except Exception:
            pass
        self._plc = None

    def read_tags(self, addresses: List[str]) -> ReadResult:
        try:
            tags = self._plc.read(*addresses)        # 自动打包 Multiple Service Packet
            if not isinstance(tags, list):
                tags = [tags]
            bad = [t for t in tags if not t]
            if bad:
                return ReadResult({}, ErrKind.BAD_ADDRESS, bad[0].error or "")
            return ReadResult({t.tag: t.value for t in tags}, None)
        except Exception as e:
            return ReadResult({}, classify(e), str(e))

    def write_tag(self, address: str, value: Any, dtype: str) -> WriteResult:
        try:
            t = self._plc.write((address, value))
            if isinstance(t, list):
                t = t[0]
            if t:
                return WriteResult(True, None)
            return WriteResult(False, ErrKind.REJECTED, t.error or "写入失败")
        except Exception as e:
            return WriteResult(False, classify(e), str(e))