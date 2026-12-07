# -*- coding: utf-8 -*-
"""单元格内嵌控件：全部只发信号/回调，不直接碰通讯。"""
from __future__ import annotations

from typing import Callable, Optional

from ..qtcompat import Qt, QTimer, Signal
from ..qtcompat import QtGui, QtWidgets
QDoubleValidator = QtGui.QDoubleValidator
(QComboBox, QFrame, QHBoxLayout, QLabel, QLineEdit,
 QPushButton, QSizePolicy, QVBoxLayout, QWidget) = (
    QtWidgets.QComboBox, QtWidgets.QFrame, QtWidgets.QHBoxLayout, QtWidgets.QLabel,
    QtWidgets.QLineEdit, QtWidgets.QPushButton, QtWidgets.QSizePolicy,
    QtWidgets.QVBoxLayout, QtWidgets.QWidget)


class SvEdit(QLineEdit):
    """设定值输入：量程 validator + 防抖提交 + 编辑保护（刷新不打断打字）。"""
    committed = Signal(float)

    def __init__(self, lo: float, hi: float, decimals: int, debounce_ms: int, parent=None):
        super().__init__(parent)
        self.setObjectName("svEdit")
        self.setAlignment(Qt.AlignCenter)
        self._lo, self._hi = lo, hi
        v = QDoubleValidator(lo, hi, decimals, self)
        v.setNotation(QDoubleValidator.StandardNotation)
        self.setValidator(v)
        self.setPlaceholderText("%g~%g" % (lo, hi))
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(debounce_ms)
        self._timer.timeout.connect(self._fire)
        self._editing = False
        self._pending: Optional[float] = None
        self.textEdited.connect(self._on_edited)
        self.editingFinished.connect(self._on_finish)

    def _on_edited(self, text: str):
        self._editing = True
        self.setProperty("bad", "false")
        self.style().unpolish(self); self.style().polish(self)
        self._timer.start()                      # 防抖：键入过程不写 PLC

    def _on_finish(self):
        self._editing = False
        self._timer.stop()
        self._fire()

    def _fire(self):
        text = self.text().strip()
        if not text:
            return
        try:
            val = float(text)
        except ValueError:
            self._mark_bad()
            return
        if not (self._lo <= val <= self._hi):
            self._mark_bad()
            return
        self._pending = val
        self.committed.emit(val)

    def _mark_bad(self):
        self.setProperty("bad", "true")
        self.style().unpolish(self); self.style().polish(self)
        self.setToolTip("超出量程 %g~%g，未下发" % (self._lo, self._hi))

    def show_value(self, val):
        """快照回显：正在编辑时不覆盖文本。"""
        if self._editing or self.hasFocus():
            return
        if val is None:
            return
        self.setText(("%." + str(self._decimals()) + "f") % float(val))

    def _decimals(self) -> int:
        return self.validator().decimals() if self.validator() else 1

    def mark_pending(self):
        self.setToolTip("下发中…")

    def mark_mismatch(self, on: bool):
        self.setProperty("bad", "true" if on else "false")
        self.style().unpolish(self); self.style().polish(self)


class RunButton(QPushButton):
    """启停按钮：点击立即给 PENDING 视觉反馈（N4），确认后才变运行色。"""
    clicked_cmd = Signal(int)      # 1 启动 / 0 停止

    def __init__(self, parent=None):
        super().__init__("OFF", parent)
        self.setObjectName("runBtn")
        self._running = False
        self._pending = False
        self._sv_zero = False
        self.clicked.connect(self._on_click)
        self._refresh()

    def set_running(self, running: bool):
        if self._pending and running == self._target_on():
            self._pending = False
        self._running = running
        self._refresh()

    def set_sv_zero(self, zero: bool):
        self._sv_zero = zero
        self._refresh()

    def set_pending(self, pending: bool):
        self._pending = pending
        self._refresh()

    def _target_on(self) -> bool:
        return not self._running

    def _on_click(self):
        if self._pending:
            return
        target = 0 if self._running else 1
        self.clicked_cmd.emit(target)

    def _refresh(self):
        self.setText("ON" if self._running else "OFF")
        self.setProperty("run", "true" if self._running else "false")
        self.setProperty("pending", "true" if self._pending else "false")
        self.style().unpolish(self); self.style().polish(self)
        # 可操作性提示（非联锁）：离线由中央置灰；SV=0 仅禁启动
        base_ok = self.isEnabled()
        self.setToolTip("设定值为 0，禁止启动（PLC 同样会拒绝）"
                        if self._sv_zero and not self._running else "")


class OptCombo(QComboBox):
    """模式/组合下拉：选择即提交。"""
    committed = Signal(int)

    def __init__(self, options: dict, parent=None):
        super().__init__(parent)
        self.setObjectName("optCombo")
        self._keys = []
        for k in sorted(options):
            self.addItem(options[k], k)
            self._keys.append(k)
        self.currentIndexChanged.connect(self._on_change)
        self._syncing = False

    def _on_change(self, idx: int):
        if self._syncing or idx < 0:
            return
        self.committed.emit(int(self.itemData(idx)))

    def show_value(self, val):
        if val is None:
            return
        idx = self.findData(int(val))
        if idx >= 0 and idx != self.currentIndex():
            self._syncing = True
            self.setCurrentIndex(idx)
            self._syncing = False


class ActCard(QFrame):
    """实际值白色小卡片 + 右上角质量 LED。"""

    def __init__(self, unit: str, decimals: int, parent=None):
        super().__init__(parent)
        self.setObjectName("actCard")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 2, 4, 2)
        lay.setSpacing(4)
        self._val = QLabel("--")
        self._val.setObjectName("actValue")
        self._unit = QLabel(unit)
        self._unit.setStyleSheet("color:#6a6a74; font-size:12px;")
        self._led = QLabel()
        self._led.setObjectName("led")
        self._led.setProperty("quality", "BAD")
        lay.addWidget(self._val, 1)
        lay.addWidget(self._unit)
        lay.addWidget(self._led, 0, Qt.AlignTop)
        self._decimals = decimals

    def update_value(self, val, quality: str):
        if val is not None and quality == "GOOD":
            self._val.setText(("%." + str(self._decimals) + "f") % float(val))
        else:
            self._val.setText("--")
        self._led.setProperty("quality", quality)
        self._led.style().unpolish(self._led); self._led.style().polish(self._led)


class ValueCard(QFrame):
    """面板模式仪表读数：标题 + 大号数值 + 单位 + 质量 LED。"""

    def __init__(self, caption: str, unit: str, decimals: int, parent=None):
        super().__init__(parent)
        self.setObjectName("readoutCard")
        self._decimals = decimals
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 4, 10, 4)
        lay.setSpacing(1)
        top = QHBoxLayout()
        top.setSpacing(6)
        self._cap = QLabel(caption)
        self._cap.setObjectName("readoutCaption")
        self._led = QLabel()
        self._led.setObjectName("led")
        self._led.setProperty("quality", "BAD")
        top.addWidget(self._cap, 1)
        top.addWidget(self._led, 0, Qt.AlignTop)
        lay.addLayout(top)
        bottom = QHBoxLayout()
        bottom.setSpacing(4)
        self._val = QLabel("--")
        self._val.setObjectName("readoutValue")
        self._unit = QLabel(unit)
        self._unit.setObjectName("readoutUnit")
        bottom.addWidget(self._val)
        bottom.addWidget(self._unit, 0, Qt.AlignBottom)
        bottom.addStretch(1)
        lay.addLayout(bottom)

    def update_value(self, val, quality: str):
        if val is not None and quality == "GOOD":
            self._val.setText(("%." + str(self._decimals) + "f") % float(val))
        else:
            self._val.setText("--")
        self._led.setProperty("quality", quality)
        self._led.style().unpolish(self._led)
        self._led.style().polish(self._led)


class StateChip(QWidget):
    """设备状态：名称 + 彩色状态胶囊（运行/停止/故障/无数据）。"""

    def __init__(self, name: str, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self._name = QLabel(name)
        self._name.setObjectName("chipName")
        self._badge = QLabel("--")
        self._badge.setObjectName("stateBadge")
        self._badge.setAlignment(Qt.AlignCenter)
        self._badge.setMinimumWidth(56)
        lay.addWidget(self._name)
        lay.addWidget(self._badge)

    def set_state(self, label: str, color: str):
        if self._badge.text() != label:
            self._badge.setText(label)
        self._badge.setStyleSheet(
            "background:%s; color:#ffffff; border:1px solid #5f5f5f; padding:2px 8px;" % color)

    def set_no_data(self):
        self.set_state("无数据", "#8a93a0")


class StatusBadge(QLabel):
    def __init__(self, parent=None):
        super().__init__("无数据", parent)
        self.setObjectName("badge")
        self.setAlignment(Qt.AlignCenter)
        self.set_color("#8a8f98")

    def set_status(self, label: str, color: str):
        if self.text() != label:
            self.setText(label)
        self.set_color(color)

    def set_color(self, color: str):
        self.setStyleSheet("background:%s;" % color)