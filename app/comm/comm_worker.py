# -*- coding: utf-8 -*-
"""通讯工作线程：轮询调度 / 写队列串行 / 写后回读 / 命令确认 / 重连状态机 / 心跳。
跨线程只传不可变快照与结果对象；本线程内禁止任何 Qt 控件操作。"""
from __future__ import annotations

import queue
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..qtcompat import QThread, Signal

from ..core.config_loader import AppConfig
from ..core.event_log import (CMD_CONFIRMED, CMD_TIMEOUT, CONN_LOST, CONN_RESTORED,
                              EXT_WRITE_SUSPECT, POLL_ERROR, READBACK_MISMATCH,
                              STATE_CHANGE, WRITE_FAIL, WRITE_OK, WRITE_REQ, EventLog)
from ..core.tag_model import ResolvedTag, TagSnapshot, build_resolved, decode_status
from .driver_base import ErrKind, ProtocolDriver


@dataclass
class WriteRequest:
    rid: int
    key: str                 # "sv_power@0"
    sem: str
    ch: int
    address: str
    value: Any
    dtype: str
    kind: str                # sv | cmd | option
    confirm_tag: Optional[str] = None
    confirm_value: Optional[int] = None
    confirm_timeout_ms: int = 3000
    verify_tol: float = 0.05


@dataclass
class _PendingVerify:
    req: WriteRequest
    due: float
    first_ok: bool = False


@dataclass
class _PendingCmd:
    req: WriteRequest
    deadline: float


class CommWorker(QThread):
    snapshot = Signal(dict)        # {key: TagSnapshot}
    conn_state = Signal(str)       # ONLINE / OFFLINE / CONNECTING
    write_result = Signal(dict)    # {rid,key,sem,ch,phase,detail,value}
    event = Signal(dict)           # 日志记录（供报警条/日志页）

    def __init__(self, driver: ProtocolDriver, cfg: AppConfig, log: EventLog):
        super().__init__()
        self.driver = driver
        self.cfg = cfg
        self.log = log
        self.resolved: List[ResolvedTag] = build_resolved(
            cfg.tags, cfg.ui.channels, cfg.ui.index_base)
        self._addr2key = {t.address: t.key for t in self.resolved}
        self._key2tag = {t.key: t for t in self.resolved}
        self._store: Dict[str, TagSnapshot] = {
            t.key: TagSnapshot() for t in self.resolved}
        self._wq: "queue.Queue[WriteRequest]" = queue.Queue()
        self._verifies: List[_PendingVerify] = []
        self._cmds: List[_PendingCmd] = []
        self._last_sv: Dict[str, Any] = {}
        self._last_status: Dict[int, str] = {}
        self._stop = False
        self._online = False
        self._fail_poll = 0
        self._hb = 0
        self._rid = 0
        self._group_idx = 0
        self._last_poll_err = ""
        self._groups = self._make_groups()

    # ---------- 对外线程安全入口 ----------
    def submit_write(self, sem: str, ch: int, value: Any, kind: str) -> int:
        tag = self._key2tag.get("%s@%d" % (sem, ch))
        if tag is None:
            return -1
        self._rid += 1
        confirm_value = tag.spec.confirm_value
        if tag.spec.toggle:
            confirm_value = int(bool(value))   # 开关型：写到 1 等 1，写到 0 等 0
        req = WriteRequest(
            rid=self._rid, key=tag.key, sem=sem, ch=ch, address=tag.address,
            value=value, dtype=tag.dtype, kind=kind,
            confirm_tag=tag.spec.confirm_tag, confirm_value=confirm_value,
            confirm_timeout_ms=tag.spec.confirm_timeout_ms,
            verify_tol=tag.spec.verify_tol)
        self._wq.put(req)
        return self._rid

    def stop(self):
        self._stop = True

    def sim_driver(self):
        return self.driver if self.driver.name == "sim" else None

    # ---------- 内部 ----------
    def _make_groups(self) -> List[List[str]]:
        g = max(1, int(self.cfg.conn.poll_groups))
        addrs = [t.address for t in self.resolved]
        return [addrs[i::g] for i in range(g)] or [addrs]

    def _emit_ev(self, kind, ch=None, sem="", old=None, new=None, detail=""):
        rec = self.log.ev(kind, ch=ch, sem=sem, old=old, new=new, detail=detail)
        self.event.emit(rec)

    def _result(self, req: WriteRequest, phase: str, detail: str = ""):
        self.write_result.emit({"rid": req.rid, "key": req.key, "sem": req.sem,
                                "ch": req.ch, "phase": phase, "detail": detail,
                                "value": req.value})

    def _merge(self, values: Dict[str, Any]):
        now = time.monotonic()
        for addr, v in values.items():
            key = self._addr2key.get(addr)
            if key is None:
                continue
            self._store[key] = TagSnapshot(value=v, quality="GOOD", ts=now)

    def _mark_all_bad(self):
        for k in self._store:
            self._store[k] = TagSnapshot(value=self._store[k].value,
                                         quality="BAD", ts=self._store[k].ts)

    def _flush_pending(self, detail: str):
        """断线时丢弃尚未下发的写请求：避免重连后补发过期命令（尤其启动/停止）。

        逐条回 FAIL，让界面清掉按钮的 pending 态，不要静默悬挂。"""
        while True:
            try:
                req = self._wq.get_nowait()
            except queue.Empty:
                break
            self._emit_ev(WRITE_FAIL, ch=req.ch, sem=req.sem, new=req.value,
                          detail=detail)
            self._result(req, "FAIL", detail)
        self._verifies.clear()
        self._cmds.clear()

    def _note_poll_error(self, rr):
        """链路在、但读不到数据（符号名错/类型不符/PLC 拒答）：记一次日志并置坏。

        同类错误只记首次，避免 250ms 刷屏；detail 变化时重新记。"""
        detail = ("%s %s" % (rr.error.name if rr.error else "", rr.detail)).strip()
        if detail == self._last_poll_err:
            return
        self._last_poll_err = detail
        self._emit_ev(POLL_ERROR, detail=detail)

    def _check_state_changes(self):
        for ch in range(self.cfg.ui.channels):
            snap = self._store.get("status@%d" % ch)
            spec = self.cfg.tags.get("status")
            if snap is None or spec is None or snap.quality != "GOOD":
                continue
            label, _ = decode_status(snap.value, spec)
            old = self._last_status.get(ch)
            if old is not None and old != label:
                self._emit_ev(STATE_CHANGE, ch=ch, sem="status", old=old, new=label)
            self._last_status[ch] = label
        for t in self.resolved:
            if not t.spec.log_change:
                continue
            snap = self._store.get(t.key)
            if snap is None or snap.quality != "GOOD":
                continue
            on = bool(snap.value)
            label = t.spec.on_label if on else t.spec.off_label
            old = self._last_status.get(t.key)
            if old is not None and old != label:
                self._emit_ev(STATE_CHANGE, ch=t.ch, sem=t.sem, old=old, new=label)
            self._last_status[t.key] = label

    def _check_ext_writes(self):
        """U4：无在途写时 sv 读回变化 → 疑似外部改写。"""
        busy = {v.req.key for v in self._verifies} | {c.req.key for c in self._cmds}
        for t in self.resolved:
            is_sv = (t.sem == "sv_power") or (t.spec.role == "wr")
            if not is_sv or t.key in busy:
                continue
            snap = self._store.get(t.key)
            if snap is None or snap.quality != "GOOD":
                continue
            old = self._last_sv.get(t.key)
            if old is not None and abs(float(snap.value) - float(old)) > 1e-6:
                self._emit_ev(EXT_WRITE_SUSPECT, ch=t.ch, sem=t.sem,
                              old=old, new=snap.value,
                              detail="无在途写时设定值变化，疑似其他写者")
            self._last_sv[t.key] = snap.value

    def _drain_writes(self):
        merged: Dict[str, WriteRequest] = {}
        order: List[str] = []
        while True:
            try:
                req = self._wq.get_nowait()
            except queue.Empty:
                break
            mk = req.key if req.kind == "sv" else "%s#%d" % (req.key, req.rid)
            if mk not in merged:
                order.append(mk)
            merged[mk] = req                      # 同通道 sv 只留最新
        for mk in order:
            self._exec_write(merged[mk])

    def _exec_write(self, req: WriteRequest):
        self._emit_ev(WRITE_REQ, ch=req.ch, sem=req.sem, new=req.value)
        wr = self.driver.write_tag(req.address, req.value, req.dtype)
        if not wr.ok:
            self._emit_ev(WRITE_FAIL, ch=req.ch, sem=req.sem, new=req.value,
                          detail=wr.detail or str(wr.error))
            self._result(req, "FAIL", wr.detail or str(wr.error))
            return
        if req.kind == "cmd":
            if not req.confirm_tag:      # 无状态位确认的开关型按钮：写成功即确认
                self._emit_ev(CMD_CONFIRMED, ch=req.ch, sem=req.sem, new=req.value)
                self._result(req, "CONFIRMED")
                return
            self._cmds.append(_PendingCmd(
                req, time.monotonic() + req.confirm_timeout_ms / 1000.0))
            self._result(req, "PENDING")
            return
        # 立即回读第一次
        rr = self.driver.read_tags([req.address])
        ok1 = (rr.error is None and
               abs(float(rr.values.get(req.address, 0)) - float(req.value)) <= req.verify_tol)
        self._verifies.append(_PendingVerify(
            req, time.monotonic() + 0.4, first_ok=ok1))
        if ok1:
            self._last_sv[req.key] = req.value
            self._emit_ev(WRITE_OK, ch=req.ch, sem=req.sem, new=req.value)
            self._result(req, "OK")
        # 不一致时等第二次回读再定论

    def _check_verifies(self):
        now = time.monotonic()
        keep = []
        for pv in self._verifies:
            if now < pv.due:
                keep.append(pv)
                continue
            rr = self.driver.read_tags([pv.req.address])
            ok2 = (rr.error is None and
                   abs(float(rr.values.get(pv.req.address, 0)) - float(pv.req.value)) <= pv.req.verify_tol)
            if pv.first_ok and ok2:
                continue                          # 已 OK，静默收尾
            if ok2:
                self._last_sv[pv.req.key] = pv.req.value
                self._emit_ev(WRITE_OK, ch=pv.req.ch, sem=pv.req.sem,
                              new=pv.req.value, detail="二次回读一致")
                self._result(pv.req, "OK")
            else:
                got = rr.values.get(pv.req.address)
                det = ("回读=%s 期望=%s" % (got, pv.req.value) if rr.error is None
                       else "回读失败：%s" % (rr.detail or rr.error))
                self._emit_ev(READBACK_MISMATCH, ch=pv.req.ch, sem=pv.req.sem,
                              old=pv.req.value, new=got,
                              detail="回读与期望不一致，不自动重写。%s" % det)
                self._result(pv.req, "MISMATCH", det)
        self._verifies = keep

    def _check_cmds(self):
        now = time.monotonic()
        keep = []
        for pc in self._cmds:
            key = "%s@%d" % (pc.req.confirm_tag, pc.req.ch)
            snap = self._store.get(key)
            if snap is not None and snap.quality == "GOOD" and \
                    int(snap.value) == int(pc.req.confirm_value):
                self._emit_ev(CMD_CONFIRMED, ch=pc.req.ch, sem=pc.req.sem,
                              new=pc.req.value)
                self._result(pc.req, "CONFIRMED")
                continue
            if now >= pc.deadline:
                self._emit_ev(CMD_TIMEOUT, ch=pc.req.ch, sem=pc.req.sem,
                              new=pc.req.value, detail="状态位未在时限内确认")
                self._result(pc.req, "TIMEOUT", "状态位未确认")
                continue
            keep.append(pc)
        self._cmds = keep

    def run(self):
        backoff = list(self.cfg.conn.reconnect_backoff_s) or [1, 2, 4, 8, 10]
        bi = 0
        poll_s = self.cfg.conn.poll_ms / 1000.0
        while not self._stop:
            if not self._online:
                self.conn_state.emit("CONNECTING")
                try:
                    self.driver.connect()
                    self._online = True
                    self._fail_poll = 0
                    bi = 0
                    self.conn_state.emit("ONLINE")
                    self._emit_ev(CONN_RESTORED, detail=self.driver.name)
                except Exception as e:
                    self.conn_state.emit("OFFLINE")
                    self._mark_all_bad()
                    self._flush_pending("通讯未建立，写请求已取消")
                    self.snapshot.emit(dict(self._store))
                    time.sleep(backoff[min(bi, len(backoff) - 1)])
                    bi += 1
                    continue
            t0 = time.monotonic()
            group = self._groups[self._group_idx % len(self._groups)]
            self._group_idx += 1
            rr = self.driver.read_tags(group)
            if rr.error in (ErrKind.TIMEOUT, ErrKind.CONN_LOST):
                self._fail_poll += 1
                if self._fail_poll >= self.cfg.conn.fail_poll_threshold:
                    self._online = False
                    try:
                        self.driver.close()
                    except Exception:
                        pass
                    self._mark_all_bad()
                    self._flush_pending("通讯中断，写请求已取消")
                    self.conn_state.emit("OFFLINE")
                    self._emit_ev(CONN_LOST, detail=rr.detail)
                    self.snapshot.emit(dict(self._store))
            elif rr.error is not None:
                # 链路正常但取不到数据（符号名/编码/类型/PLC 拒答）。
                # 必须显式置坏并记日志，否则界面会停在“在线”却全是陈旧值。
                self._fail_poll += 1
                self._note_poll_error(rr)
                if self._fail_poll >= self.cfg.conn.fail_poll_threshold:
                    self._mark_all_bad()
                    self.snapshot.emit(dict(self._store))
                self._drain_writes()
                self._check_cmds()
            else:
                self._fail_poll = 0
                self._last_poll_err = ""
                self._merge(rr.values)
                self._drain_writes()
                self._check_verifies()
                self._check_cmds()
                self._check_state_changes()
                self._check_ext_writes()
                if self.cfg.conn.heartbeat_enable:
                    self._hb = (self._hb + 1) & 0xFFFF
                    self.driver.write_tag(self.cfg.heartbeat_address, self._hb, "uint")
                self.snapshot.emit(dict(self._store))
            elapsed = time.monotonic() - t0
            time.sleep(max(0.0, poll_s - elapsed))
        try:
            self.driver.close()
        except Exception:
            pass