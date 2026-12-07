# -*- coding: utf-8 -*-
"""通道表格页：独立固定双级表头 + 数据表内嵌控件 + 差量刷新 + 汇总条。"""
from __future__ import annotations

import time
from typing import Callable, Dict, List, Optional

from ..qtcompat import Qt, Signal, QtWidgets
(QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QLabel, QSizePolicy,
 QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget) = (
    QtWidgets.QAbstractItemView, QtWidgets.QFrame, QtWidgets.QHBoxLayout,
    QtWidgets.QHeaderView, QtWidgets.QLabel, QtWidgets.QSizePolicy,
    QtWidgets.QTableWidget, QtWidgets.QTableWidgetItem, QtWidgets.QVBoxLayout,
    QtWidgets.QWidget)

from ..core.config_loader import AppConfig
from ..core.tag_model import TagSnapshot, decode_status
from .widgets import ActCard, OptCombo, RunButton, StatusBadge, SvEdit

# 列定义：(字段, 子表头, 组表头或None, 宽度)
COLS = [
    ("ch",     "通道编号", None,        96),
    ("status", "状态",     None,        88),
    ("target", "靶材",     None,        100),
    ("run",    "电源启动", None,        104),
    ("mode",   "电源模式", None,        112),
    ("combo",  "电源组合选择", None,    130),
    ("sv",     "设定值 SV", None,       124),
    ("p",      "P(Kw)",   "实际值",     110),
    ("v",      "V(V)",    None,         110),
    ("i",      "I(A)",    None,         110),
]
GROUP_SPAN = {"p": 3}          # "实际值" 组跨 3 列


class ChannelTablePage(QWidget):
    write_requested = Signal(str, int, object, str)   # sem, ch, value, kind

    def __init__(self, cfg: AppConfig, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self._rows: List[dict] = []
        self._write_enabled = True
        self._last_values: Dict[str, object] = {}
        root = QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 6)
        root.setSpacing(6)

        title = QLabel(cfg.ui.title)
        title.setObjectName("panelTitle")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet("font-size:20px;")
        root.addWidget(title)

        panel = QFrame()
        panel.setObjectName("panel")
        pl = QVBoxLayout(panel)
        pl.setContentsMargins(8, 8, 8, 8)
        pl.setSpacing(4)

        sv = cfg.tags.get("sv_power")
        hint = QLabel("量程  P:%g~%g%s   I:%g~%gA   （越界禁止输入，PLC 侧独立钳位）"
                      % (sv.min or 0, sv.max or 20, sv.unit or "Kw", 0, 72))
        hint.setObjectName("rangeHint")
        hint.setAlignment(Qt.AlignCenter)
        pl.addWidget(hint)

        # ---- 独立固定双级表头 ----
        self.head = QTableWidget(2, len(COLS))
        self.head.setObjectName("chTable")
        self.head.verticalHeader().hide()
        self.head.horizontalHeader().hide()
        self.head.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.head.setSelectionMode(QAbstractItemView.NoSelection)
        self.head.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.head.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.head.setFixedHeight(78)
        self.head.setShowGrid(False)
        c = 0
        while c < len(COLS):
            field, sub, group, width = COLS[c]
            self.head.setColumnWidth(c, width)
            if group:
                span = GROUP_SPAN.get(field, 1)
                self.head.setSpan(0, c, 1, span)
                g = QTableWidgetItem(group)
                g.setTextAlignment(Qt.AlignCenter)
                self.head.setItem(0, c, g)
                for k in range(span):
                    s = QTableWidgetItem(COLS[c + k][1])
                    s.setTextAlignment(Qt.AlignCenter)
                    self.head.setItem(1, c + k, s)
                c += span
            else:
                self.head.setSpan(0, c, 2, 1)
                it = QTableWidgetItem(sub)
                it.setTextAlignment(Qt.AlignCenter)
                self.head.setItem(0, c, it)
                c += 1
        for r in range(2):
            for cc in range(len(COLS)):
                item = self.head.item(r, cc)
                if item:
                    item.setBackground(Qt.transparent)
        self.head.setStyleSheet(
            "QTableWidget{background:#e2e1e9;border:1px solid #9c9aa8;}"
            "QTableWidget::item{font-weight:bold;color:#26262e;}")
        pl.addWidget(self.head)

        # ---- 数据表 ----
        self.table = QTableWidget(cfg.ui.channels, len(COLS))
        self.table.setObjectName("chTable")
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(True)
        for c, (_, _, _, width) in enumerate(COLS):
            self.table.setColumnWidth(c, width)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.head.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.horizontalHeader().sectionResized.connect(self._sync_head_width)
        for ch in range(cfg.ui.channels):
            self.table.setRowHeight(ch, 60)
            self._build_row(ch)
        pl.addWidget(self.table, 1)
        root.addWidget(panel, 1)

        # ---- 汇总条 ----
        bar = QFrame()
        bar.setObjectName("summaryBar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(12, 6, 12, 6)
        l1 = QLabel("运行通道数")
        l1.setObjectName("sumLabel")
        self._sum_run = QLabel("0 / %d" % cfg.ui.channels)
        self._sum_run.setObjectName("sumValue")
        l2 = QLabel("总功率")
        l2.setObjectName("sumLabel")
        self._sum_pow = QLabel("0.0 kW")
        self._sum_pow.setObjectName("sumValue")
        self._conn_lbl = QLabel("通讯：--")
        self._conn_lbl.setObjectName("sumLabel")
        bl.addWidget(l1); bl.addWidget(self._sum_run)
        bl.addSpacing(28)
        bl.addWidget(l2); bl.addWidget(self._sum_pow)
        bl.addStretch(1)
        bl.addWidget(self._conn_lbl)
        root.addWidget(bar)

    # ---------- 行构建 ----------
    def _build_row(self, ch: int):
        t = self.table
        row: dict = {"ch": ch}
        it = QTableWidgetItem("阴极%d" % (ch + 1))
        it.setTextAlignment(Qt.AlignCenter)
        t.setItem(ch, 0, it)

        badge = StatusBadge()
        t.setCellWidget(ch, 1, self._center(badge))
        row["badge"] = badge

        tgt = QLabel(self.cfg.ui.targets[ch] if ch < len(self.cfg.ui.targets) else "靶材%d" % (ch + 1))
        tgt.setObjectName("cellPlain")
        tgt.setAlignment(Qt.AlignCenter)
        t.setCellWidget(ch, 2, tgt)

        run = RunButton()
        run.clicked_cmd.connect(lambda val, c=ch: self._on_run(c, val))
        t.setCellWidget(ch, 3, self._center(run))
        row["run"] = run

        mode = OptCombo(self.cfg.tags["mode_cmd"].options if "mode_cmd" in self.cfg.tags else {0: "恒功率"})
        mode.committed.connect(lambda val, c=ch: self.write_requested.emit("mode_cmd", c, val, "option"))
        t.setCellWidget(ch, 4, self._center(mode))
        row["mode"] = mode

        combo = OptCombo(self.cfg.tags["combo_cmd"].options if "combo_cmd" in self.cfg.tags else {1: "1个"})
        combo.committed.connect(lambda val, c=ch: self.write_requested.emit("combo_cmd", c, val, "option"))
        t.setCellWidget(ch, 5, self._center(combo))
        row["combo"] = combo

        svspec = self.cfg.tags["sv_power"]
        sv = SvEdit(svspec.min or 0.0, svspec.max or 20.0, svspec.decimals, svspec.debounce_ms)
        sv.committed.connect(lambda val, c=ch: self._on_sv(c, val))
        t.setCellWidget(ch, 6, self._center(sv))
        row["sv"] = sv

        for col, sem, unit in ((7, "act_power", "Kw"), (8, "act_volt", "V"), (9, "act_curr", "A")):
            card = ActCard(unit, 2 if sem != "act_volt" else 1)
            t.setCellWidget(ch, col, self._center(card, pad=4))
            row[sem] = card
        self._rows.append(row)

    def _center(self, w: QWidget, pad: int = 6) -> QWidget:
        box = QWidget()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(pad, 3, pad, 3)
        lay.addWidget(w)
        return box

    def _sync_head_width(self, col: int, old: int, new: int):
        self.head.setColumnWidth(col, new)

    # ---------- 用户操作 ----------
    def _on_sv(self, ch: int, val: float):
        self._rows[ch]["sv"].mark_pending()
        self.write_requested.emit("sv_power", ch, val, "sv")

    def _on_run(self, ch: int, val: int):
        btn = self._rows[ch]["run"]
        btn.set_pending(True)                     # 点击立即视觉反馈（N4）
        sem = "run_cmd" if val == 1 else "stop_cmd"
        if sem not in self.cfg.tags:
            sem = "run_cmd"
        self.write_requested.emit(sem, ch, val, "cmd")

    # ---------- 刷新 ----------
    def on_snapshot(self, snap: Dict[str, TagSnapshot], online: bool):
        now = time.monotonic()
        run_count = 0
        total = 0.0
        for row in self._rows:
            ch = row["ch"]
            st = snap.get("status@%d" % ch)
            spec = self.cfg.tags.get("status")
            if st and spec:
                label, color = decode_status(st.value, spec)
                if st.quality != "GOOD":
                    label, color = "离线", "#8a8f98"
                row["badge"].set_status(label, color)
                running = (label == "运行")
            else:
                running = False
            row["run"].set_running(running)
            if running:
                run_count += 1
            sv = snap.get("sv_power@%d" % ch)
            if sv:
                row["sv"].show_value(sv.value if sv.quality == "GOOD" else None)
                row["run"].set_sv_zero(float(sv.value or 0) <= 0)
            for sem in ("mode_cmd", "combo_cmd"):
                s = snap.get("%s@%d" % (sem, ch))
                if s and s.quality == "GOOD":
                    row[sem.replace("_cmd", "")].show_value(s.value)
            for sem in ("act_power", "act_volt", "act_curr"):
                s = snap.get("%s@%d" % (sem, ch))
                q = "GOOD" if (s and s.quality == "GOOD" and now - s.ts <= 1.0) else "BAD"
                if s and s.quality == "GOOD" and now - s.ts > 0.6:
                    q = "STALE"
                row[sem].update_value(s.value if s else None, q)
                if sem == "act_power" and s and q == "GOOD":
                    total += float(s.value or 0)
        self._sum_run.setText("%d / %d" % (run_count, self.cfg.ui.channels))
        self._sum_pow.setText("%.1f kW" % total)

    def on_conn(self, state: str):
        self._conn_lbl.setText("通讯：%s" % {"ONLINE": "在线", "OFFLINE": "中断",
                                            "CONNECTING": "重连中"}.get(state, state))

    def on_write_result(self, res: dict):
        ch = res.get("ch", 0)
        if ch >= len(self._rows):
            return
        row = self._rows[ch]
        phase = res.get("phase")
        if res.get("sem") in ("run_cmd", "stop_cmd"):
            if phase == "CONFIRMED":
                row["run"].set_pending(False)
            elif phase in ("FAIL", "TIMEOUT"):
                row["run"].set_pending(False)
        elif res.get("sem") == "sv_power":
            row["sv"].mark_mismatch(phase == "MISMATCH")

    def set_write_enabled(self, on: bool):
        self._write_enabled = on
        for row in self._rows:
            for key in ("sv", "run", "mode", "combo"):
                row[key].setEnabled(on)