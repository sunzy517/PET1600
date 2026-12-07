# -*- coding: utf-8 -*-
"""仿真驱动：内存 PLC 模型 + 故障注入，供开发/验收/无 PLC 演示。"""
from __future__ import annotations

import random
import threading
import time
from typing import Any, Dict, List

from .driver_base import ErrKind, ProtocolDriver, ReadResult, WriteResult, classify


class SimDriver(ProtocolDriver):
    name = "sim"

    def __init__(self, resolved_tags, channels: int, generic: bool = False):
        self._lock = threading.Lock()
        self._online = True
        self._reject = False
        self._offset: Dict[str, float] = {}       # 回读偏差注入
        self._ext_write: Dict[str, Any] = {}      # 外部改写注入（一次性）
        self._status_override: Dict[int, int] = {}
        self._generic = generic
        self._pv_state: Dict[str, float] = {}
        self._forced: Dict[str, bool] = {}
        self._mem: Dict[str, Any] = {}
        if generic:
            self._init_generic(resolved_tags)
            self._resolved = resolved_tags
            self._hb_addr = "HmiHeartbeat"
            self._mem[self._hb_addr] = 0
            return
        self._sv: Dict[int, float] = {}
        self._run: Dict[int, int] = {}
        self._act: Dict[int, float] = {}
        self._channels = channels
        for ch in range(channels):
            self._sv[ch] = 5.0
            self._run[ch] = 0
            self._act[ch] = 0.0
        for t in resolved_tags:
            if t.sem == "sv_power":
                self._mem[t.address] = self._sv[t.ch]
            elif t.sem == "run_cmd":
                self._mem[t.address] = 0
            elif t.sem == "status":
                self._mem[t.address] = 0
            elif t.sem == "mode_cmd":
                self._mem[t.address] = 0
            elif t.sem == "combo_cmd":
                self._mem[t.address] = 1
            elif t.sem.startswith("act_"):
                self._mem[t.address] = 0.0
        self._hb_addr = "HmiHeartbeat"
        self._mem[self._hb_addr] = 0
        self._resolved = resolved_tags

    # ---- 通用变量模型（schema2 面板模式） ----
    def _init_generic(self, resolved_tags):
        for t in resolved_tags:
            if t.dtype == "bool":
                self._mem[t.address] = False
            else:
                v = 0.0
                if t.spec.role == "wr":
                    v = float(t.spec.min or 0.0)
                self._mem[t.address] = v
                if t.spec.role == "pv":
                    self._pv_state[t.address] = 0.0

    def _generic_dynamics(self):
        m = self._mem
        run = bool(m.get("%MX1029.0", False))
        p_set = float(m.get("%MD454", 0.0))
        v_set = float(m.get("%MD452", 0.0))
        i_set = float(m.get("%MD453", 0.0))
        p_act = self._pv_state.get("%MD268", 0.0)
        p_act += ((p_set if run else 0.0) - p_act) * 0.35
        if run:
            p_act += random.uniform(-0.03, 0.03)
        p_act = max(0.0, p_act)
        self._pv_state["%MD268"] = p_act
        m["%MD268"] = round(p_act, 2)
        m["%MD266"] = round(v_set if run else 0.0, 1)
        m["%MD267"] = round(i_set if run else 0.0, 2)
        m["%MX1029.7"] = run and p_act > 0.5 * max(p_set, 0.1)
        m["%MX1019.2"] = run and float(m.get("%MD459", 0)) == 1
        m["%MX1019.3"] = run and float(m.get("%MD459", 0)) == 2
        for pv, wr, ind in (("%MD295", "%MD409", "%MX1022.2"),
                            ("%MD296", "%MD410", "%MX1022.3")):
            cur = self._pv_state.get(pv, 25.0)
            tgt = float(m.get(wr, 0.0))
            cur += (tgt - cur) * 0.05
            self._pv_state[pv] = cur
            m[pv] = round(cur, 1)
            m[ind] = bool(m.get("%MX1002." + ind[-1], False)) and tgt > cur + 0.5
        m["%MD284"] = round(0.5 + random.uniform(-0.02, 0.02), 3)
        for a in ("%MD313", "%MD314", "%MD315"):
            cur = self._pv_state.get(a, 25.0)
            cur += (26.0 - cur) * 0.02 + random.uniform(-0.05, 0.05)
            self._pv_state[a] = cur
            m[a] = round(cur, 1)
    def set_forced_bool(self, address: str, on):
        """on=None 取消强制。"""
        with self._lock:
            if on is None:
                self._forced.pop(address, None)
                self._mem[address] = False      # 取消强制即复位
            else:
                self._forced[address] = bool(on)

    # ---- 故障注入 API（仅仿真） ----
    def set_online(self, on: bool):
        with self._lock:
            self._online = on

    def set_reject(self, on: bool):
        with self._lock:
            self._reject = on

    def set_readback_offset(self, address: str, offset: float):
        with self._lock:
            self._offset[address] = offset

    def inject_external_write(self, address: str, value: Any):
        with self._lock:
            self._ext_write[address] = value

    def set_status_override(self, ch: int, status: int):
        with self._lock:
            self._status_override[ch] = status

    # ---- 协议接口 ----
    def connect(self) -> None:
        with self._lock:
            if not self._online:
                raise ConnectionError("仿真: PLC 不可达")

    def close(self) -> None:
        pass

    def _dynamics(self):
        for ch in range(self._channels):
            sv = self._sv[ch]
            run = self._run[ch]
            if ch in self._status_override:
                st = self._status_override[ch]
            elif run == 1 and sv > 0:
                st = 1
            else:
                st = 0
            target = sv if st == 1 else 0.0
            self._act[ch] += (target - self._act[ch]) * 0.35
            if st == 1:
                self._act[ch] += random.uniform(-0.05, 0.05)
            for t in self._resolved:
                if t.ch != ch:
                    continue
                if t.sem == "status":
                    self._mem[t.address] = st
                elif t.sem == "act_power":
                    self._mem[t.address] = round(max(0.0, self._act[ch]), 2)
                elif t.sem == "act_volt":
                    self._mem[t.address] = round(300 + self._act[ch] * 8 + random.uniform(-2, 2), 1) if st == 1 else 0.0
                elif t.sem == "act_curr":
                    p = max(0.0, self._act[ch])
                    self._mem[t.address] = round(p * 1000 / 340.0, 2) if st == 1 else 0.0

    def read_tags(self, addresses: List[str]) -> ReadResult:
        with self._lock:
            if not self._online:
                return ReadResult({}, ErrKind.CONN_LOST, "仿真: 连接断开")
            for addr, val in list(self._ext_write.items()):
                self._mem[addr] = val
                for t in self._resolved:
                    if t.address == addr and t.sem == "sv_power":
                        self._sv[t.ch] = float(val)
                del self._ext_write[addr]
            if self._generic:
                self._generic_dynamics()
                for addr in list(self._forced.keys()):
                    self._mem[addr] = self._forced.pop(addr)
            else:
                self._dynamics()
            out = {}
            try:
                for a in addresses:
                    v = self._mem[a]
                    if a in self._offset:
                        v = float(v) + self._offset[a]
                    out[a] = v
            except KeyError as e:
                return ReadResult({}, ErrKind.BAD_ADDRESS, str(e))
            return ReadResult(out, None)

    def write_tag(self, address: str, value: Any, dtype: str) -> WriteResult:
        with self._lock:
            if not self._online:
                return WriteResult(False, ErrKind.CONN_LOST, "仿真: 连接断开")
            if self._reject:
                return WriteResult(False, ErrKind.REJECTED, "仿真: PLC 拒绝写入")
            if self._generic:
                return self._generic_write(address, value)
            # 模拟 PLC 侧独立联锁（C4）：SV=0 禁止启动
            for t in self._resolved:
                if t.address == address and t.sem == "run_cmd":
                    if int(value) == 1 and self._sv[t.ch] <= 0:
                        return WriteResult(False, ErrKind.REJECTED,
                                           "PLC 联锁: 设定值为 0 禁止启动")
                    self._run[t.ch] = int(value)
            if address == self._hb_addr:
                self._mem[address] = int(value) & 0xFFFF
                return WriteResult(True, None)
            for t in self._resolved:
                if t.address == address and t.sem == "sv_power":
                    v = float(value)
                    lo = t.spec.min if t.spec.min is not None else 0.0
                    hi = t.spec.max if t.spec.max is not None else 20.0
                    v = min(max(v, lo), hi)      # PLC 侧钳位
                    self._sv[t.ch] = v
                    self._mem[address] = v
                    return WriteResult(True, None)
            if address not in self._mem:
                return WriteResult(False, ErrKind.BAD_ADDRESS, address)
            self._mem[address] = value
            return WriteResult(True, None)

    def _generic_write(self, address: str, value: Any) -> WriteResult:
        m = self._mem
        if address in ("%MX1002.2", "%MX1002.3"):     # 加热开/关（电平）
            m[address] = bool(value)
            return WriteResult(True, None)
        if address == "%MD455":                      # 启停给定字
            on = float(value) != 0
            if on and float(m.get("%MD454", 0.0)) <= 0:
                return WriteResult(False, ErrKind.REJECTED,
                                   "PLC 联锁: 给定功率为 0 禁止启动")
            m[address] = float(value)
            m["%MX1029.0"] = on
            return WriteResult(True, None)
        if address == "%MX1007.1":                   # 启动点动按钮
            if bool(value):
                if float(m.get("%MD454", 0.0)) <= 0:
                    return WriteResult(False, ErrKind.REJECTED,
                                       "PLC 联锁: 给定功率为 0 禁止启动")
                m["%MX1029.0"] = True
            m[address] = bool(value)
            return WriteResult(True, None)
        for t in self._resolved:
            if t.address == address and t.spec.role == "wr":
                v = float(value)
                lo = t.spec.min if t.spec.min is not None else 0.0
                hi = t.spec.max if t.spec.max is not None else 99999.0
                m[address] = min(max(v, lo), hi)     # PLC 侧钳位
                return WriteResult(True, None)
        if address not in m:
            return WriteResult(False, ErrKind.BAD_ADDRESS, address)
        m[address] = value
        return WriteResult(True, None)