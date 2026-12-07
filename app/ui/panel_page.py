# -*- coding: utf-8 -*-
"""面板模式工作区：按分组渲染设备卡片。

布局规则：
- 变量多的主设备组（>6 个变量）通栏展示；
- 其余辅设备组两两并排，避免出现大片空白；
- 每组内部依次为 状态区 / 实时参数 / 工艺设定 / 命令区。
写操作仅设值/发命令，所有联锁与保护在 PLC 侧。"""
from __future__ import annotations

import time
from typing import Dict, List

from ..qtcompat import Qt, QTimer, Signal, QtWidgets
(QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
 QScrollArea, QVBoxLayout, QWidget) = (
    QtWidgets.QFrame, QtWidgets.QGridLayout, QtWidgets.QHBoxLayout,
    QtWidgets.QLabel, QtWidgets.QPushButton, QtWidgets.QScrollArea,
    QtWidgets.QVBoxLayout, QtWidgets.QWidget)

from ..core.config_loader import AppConfig
from ..core.tag_model import TagDef, TagSnapshot
from .widgets import StateChip, SvEdit, ValueCard

WIDE_TAG_THRESHOLD = 6          # 超过该数量的分组视为主设备，通栏显示


class PanelPage(QWidget):
    write_requested = Signal(str, int, object, str)   # sem, ch, value, kind

    def __init__(self, cfg: AppConfig, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self._online = False
        self._wr_widgets: Dict[str, SvEdit] = {}
        self._btn_widgets: Dict[str, QPushButton] = {}
        self._ind_widgets: Dict[str, StateChip] = {}
        self._pv_cards: Dict[str, ValueCard] = {}
        self._specs: Dict[str, TagDef] = cfg.tags
        self._pulse_timers: Dict[str, QTimer] = {}
        self._start_pending = False
        self._toggle_on: Dict[str, bool] = {}
        self._pending_toggle: Dict[str, int] = {}

        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 8, 12, 4)
        outer.setSpacing(0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setObjectName("workScroll")
        body = QWidget()
        body.setObjectName("workspace")
        col = QVBoxLayout(body)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(8)

        wide, others = self._split_groups()
        for g in wide:
            col.addWidget(self._build_group(g, wide=True))
        i = 0
        while i < len(others):
            row = QHBoxLayout()
            row.setSpacing(8)
            for g in others[i:i + 2]:
                row.addWidget(self._build_group(g, wide=False), 1)
            if len(others[i:i + 2]) == 1:      # 落单的组占满整行，避免拉伸变形
                row.addStretch(1)
            col.addLayout(row, 1)              # 辅设备区吸收多余高度，避免底部大片空白
            i += 2
        if not others:
            col.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll)

    # ---------- 分组划分 ----------
    def _split_groups(self):
        counts = {}
        for g in self.cfg.groups:
            counts[g.get("id")] = sum(1 for t in self._specs.values()
                                      if t.group == g.get("id"))
        wide = [g for g in self.cfg.groups if counts.get(g.get("id"), 0) > WIDE_TAG_THRESHOLD]
        if not wide and self.cfg.groups:       # 全部是小组时，最大的一组仍通栏
            big = max(self.cfg.groups, key=lambda g: counts.get(g.get("id"), 0))
            wide = [big]
        others = [g for g in self.cfg.groups if g not in wide]
        return wide, others

    # ---------- 卡片构建 ----------
    def _build_group(self, g: dict, wide: bool) -> QWidget:
        frame = QFrame()
        frame.setObjectName("devicePanel")
        lay = QVBoxLayout(frame)
        lay.setContentsMargins(14, 6, 14, 8)
        lay.setSpacing(5)

        members = [(sem, t) for sem, t in self._specs.items() if t.group == g.get("id")]

        # 标题行：标题 + 状态胶囊
        head = QHBoxLayout()
        head.setSpacing(8)
        title = QLabel(g.get("title", g.get("id", "")))
        title.setObjectName("deviceTitle")
        head.addWidget(title)
        head.addStretch(1)
        inds = [(s, t) for s, t in members if t.role in ("ind", "alm")]
        for i, (sem, t) in enumerate(inds):
            chip = StateChip(t.label)
            self._ind_widgets[sem] = chip
            head.addWidget(chip)
            if i < len(inds) - 1:
                head.addSpacing(6)
        lay.addLayout(head)

        rule = QFrame()
        rule.setObjectName("panelRule")
        rule.setFixedHeight(1)
        lay.addWidget(rule)

        # 实时参数
        pvs = [(s, t) for s, t in members if t.role == "pv"]
        if pvs:
            lay.addWidget(self._section_label("实时参数"))
            grid = QGridLayout()
            grid.setSpacing(5)
            pv_cols = 3 if wide else 2
            for i, (sem, t) in enumerate(pvs):
                card = ValueCard(t.label, t.unit, t.decimals)
                self._pv_cards[sem] = card
                grid.addWidget(card, i // pv_cols, i % pv_cols)
            for c in range(pv_cols):
                grid.setColumnStretch(c, 1)
            lay.addLayout(grid)

        # 工艺设定
        wrs = [(s, t) for s, t in members if t.role == "wr"]
        if wrs:
            lay.addWidget(self._section_label("工艺设定"))
            grid = QGridLayout()
            grid.setHorizontalSpacing(18)
            grid.setVerticalSpacing(5)
            wr_cols = 4 if wide else 2
            for i, (sem, t) in enumerate(wrs):
                grid.addWidget(self._wr_field(sem, t), i // wr_cols, i % wr_cols)
            for c in range(wr_cols):
                grid.setColumnStretch(c, 1)
            lay.addLayout(grid)

        # 命令区
        btns = [(s, t) for s, t in members if t.role == "btn"]
        if btns:
            row = QHBoxLayout()
            row.setSpacing(12)
            for sem, t in btns:
                b = QPushButton(t.label)
                b.setObjectName("actionBtn")
                b.setMinimumSize(160, 38)
                b.clicked.connect(lambda checked=False, s=sem: self._on_btn(s))
                self._btn_widgets[sem] = b
                row.addWidget(b)
            if any(s == "WR_清洗启停" for s, _t in members):
                stop = QPushButton("清洗停止")
                stop.setObjectName("stopBtn")
                stop.setMinimumSize(120, 38)
                stop.clicked.connect(self._on_stop)
                self._stop_btn = stop
                row.addWidget(stop)
            row.addStretch(1)
            lay.addLayout(row)

        if not wide:
            lay.addStretch(1)
        return frame

    @staticmethod
    def _section_label(text: str) -> QLabel:
        lab = QLabel(text)
        lab.setObjectName("sectionLabel")
        return lab

    def _wr_field(self, sem: str, t: TagDef) -> QWidget:
        wrap = QWidget()
        row = QHBoxLayout(wrap)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        name = QLabel(t.label)
        name.setObjectName("setLabel")
        name.setFixedWidth(76)
        lo = t.min if t.min is not None else 0.0
        hi = t.max if t.max is not None else 99999.0
        ed = SvEdit(lo, hi, t.decimals, t.debounce_ms)
        ed.setMinimumHeight(30)
        ed.setToolTip("%s（量程 %g~%g%s）" % (t.label, lo, hi,
                                              " " + t.unit if t.unit else ""))
        ed.committed.connect(lambda v, s=sem: self._on_wr(s, v))
        self._wr_widgets[sem] = ed
        row.addWidget(name)
        row.addWidget(ed, 1)
        unit = QLabel(t.unit)
        unit.setObjectName("unitLabel")
        unit.setFixedWidth(28)
        row.addWidget(unit)
        return wrap

    # ---------- 操作 ----------
    def _on_wr(self, sem: str, val: float):
        self.write_requested.emit(sem, 0, val, "sv")

    def _on_btn(self, sem: str):
        t = self._specs[sem]
        b = self._btn_widgets[sem]
        b.setProperty("pending", "true")
        b.style().unpolish(b); b.style().polish(b)
        if t.toggle:
            new = 0 if self._toggle_on.get(sem) else 1
            self._pending_toggle[sem] = new
            self.write_requested.emit(sem, 0, new, "cmd")
            return
        # 现场语义：WR_清洗启停=1 运行；Btn_清洗启动 为启动触发（脉冲）。
        # 启动时先下发 WR=1，确认成功后再脉冲 Btn，避免未使能就触发。
        if sem == "Btn_清洗启动" and "WR_清洗启停" in self._specs:
            self._start_pending = True
            self.write_requested.emit("WR_清洗启停", 0, 1, "sv")
            return
        self._pulse_now(sem)

    def _pulse_now(self, sem: str):
        t = self._specs[sem]
        val = t.value if t.value is not None else 1
        self.write_requested.emit(sem, 0, val, "cmd")
        if t.pulse_ms > 0:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.timeout.connect(lambda s=sem: self._pulse_end(s))
            self._pulse_timers[sem] = timer
            timer.start(t.pulse_ms)

    def _on_stop(self):
        # 停止：直接下发 WR_清洗启停=0
        self.write_requested.emit("WR_清洗启停", 0, 0, "sv")

    def _pulse_end(self, sem: str):
        self.write_requested.emit(sem, 0, 0, "cmd")
        b = self._btn_widgets.get(sem)
        if b:
            b.setProperty("pending", "false")
            b.style().unpolish(b); b.style().polish(b)

    # ---------- 刷新 ----------
    def on_snapshot(self, snap: Dict[str, TagSnapshot], online: bool):
        now = time.monotonic()
        for sem, card in self._pv_cards.items():
            s = snap.get("%s@0" % sem)
            q = "BAD"
            if s and s.quality == "GOOD":
                q = "GOOD" if now - s.ts <= 1.0 else "STALE"
            card.update_value(s.value if s else None, q)
        for sem, chip in self._ind_widgets.items():
            t = self._specs[sem]
            s = snap.get("%s@0" % sem)
            if not s or s.quality != "GOOD":
                chip.set_no_data()
                continue
            on = bool(s.value)
            chip.set_state(t.on_label if on else t.off_label,
                           t.on_color if on else t.off_color)
        for sem, b in self._btn_widgets.items():
            t = self._specs[sem]
            if not t.toggle:
                continue
            b.setProperty("on", "true" if self._toggle_on.get(sem) else "false")
            b.style().unpolish(b); b.style().polish(b)
        for sem, ed in self._wr_widgets.items():
            s = snap.get("%s@0" % sem)
            if s and s.quality == "GOOD":
                ed.show_value(s.value)

    def on_conn(self, state: str):
        self._online = (state == "ONLINE")

    def on_write_result(self, res: dict):
        sem = res.get("sem", "")
        phase = res.get("phase")
        if sem == "WR_清洗启停" and self._start_pending:
            if phase in ("OK", "CONFIRMED"):
                self._start_pending = False
                self._pulse_now("Btn_清洗启动")
            elif phase in ("FAIL", "TIMEOUT", "MISMATCH"):
                self._start_pending = False
                for b in self._btn_widgets.values():
                    b.setProperty("pending", "false")
                    b.style().unpolish(b); b.style().polish(b)
        if sem in self._pending_toggle:
            if phase in ("OK", "CONFIRMED"):
                self._toggle_on[sem] = bool(self._pending_toggle.pop(sem))
            elif phase in ("FAIL", "TIMEOUT", "MISMATCH"):
                self._pending_toggle.pop(sem, None)
            if sem in self._btn_widgets:
                b = self._btn_widgets[sem]
                b.setProperty("on", "true" if self._toggle_on.get(sem) else "false")
                b.style().unpolish(b); b.style().polish(b)
        if sem in self._btn_widgets and phase in ("FAIL", "TIMEOUT", "CONFIRMED", "OK"):
            b = self._btn_widgets[sem]
            b.setProperty("pending", "false")
            b.style().unpolish(b); b.style().polish(b)
        if sem in self._wr_widgets:
            self._wr_widgets[sem].mark_mismatch(phase == "MISMATCH")

    def set_write_enabled(self, on: bool):
        ws = list(self._wr_widgets.values()) + list(self._btn_widgets.values())
        if getattr(self, "_stop_btn", None) is not None:
            ws.append(self._stop_btn)
        for w in ws:
            w.setEnabled(on)
