# -*- coding: utf-8 -*-
"""欧姆龙 NX/NJ 驱动适配（aphyt）。库缺失时仅影响本驱动，不影响 sim/ab。"""
from __future__ import annotations

from typing import Any, List

from .driver_base import ProtocolDriver, ReadResult, WriteResult, classify


class OmronDriver(ProtocolDriver):
    name = "omron"

    def __init__(self, ip: str, port: int = 44818, timeout_ms: int = 1000):
        self._ip = ip
        self._timeout = timeout_ms / 1000.0
        self._plc = None

    def connect(self) -> None:
        from aphyt import omron                      # 延迟导入
        self._plc = omron.NSeries(self._ip)

    def close(self) -> None:
        try:
            if self._plc is not None:
                self._plc.close_explicit()
        except Exception:
            pass
        self._plc = None

    def read_tags(self, addresses: List[str]) -> ReadResult:
        vals = {}
        try:
            for a in addresses:                      # 数组/UDT 地址一次返回整组
                vals[a] = self._plc.read_variable(a)
            return ReadResult(vals, None)
        except Exception as e:
            return ReadResult({}, classify(e), str(e))

    def write_tag(self, address: str, value: Any, dtype: str) -> WriteResult:
        try:
            self._plc.write_variable(address, value)
            return WriteResult(True, None)
        except Exception as e:
            return WriteResult(False, classify(e), str(e))