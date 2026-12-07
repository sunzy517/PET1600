# -*- coding: utf-8 -*-
"""Qt 绑定兼容层：优先 PySide6；导入失败（如本机 DLL 损坏）自动回退 PyQt5。
业务代码统一 `from .qtcompat import QtCore/QtGui/QtWidgets/QtNetwork/Signal/...`。
枚举统一用 Qt6 作用域写法，PyQt5 侧由 _scope_enums 补齐别名。"""
from __future__ import annotations

import enum
import os

_force = os.environ.get("HMI_QT_BINDING", "").strip()
BINDING = "PySide6"
if _force == "PyQt5":
    BINDING = "PyQt5"
    from PyQt5 import QtCore, QtGui, QtWidgets
    from PyQt5.QtCore import Qt, QThread, QTimer
    from PyQt5.QtCore import pyqtSignal as Signal
    from PyQt5.QtCore import pyqtSlot as Slot
else:
    try:
        from PySide6 import QtCore, QtGui, QtWidgets
        from PySide6.QtCore import Qt, QThread, QTimer, Signal, Slot
    except Exception:                               # noqa: BLE001 - DLL 损坏等
        BINDING = "PyQt5"
        from PyQt5 import QtCore, QtGui, QtWidgets
        from PyQt5.QtCore import Qt, QThread, QTimer
        from PyQt5.QtCore import pyqtSignal as Signal
        from PyQt5.QtCore import pyqtSlot as Slot


def _scope_enums():
    """把 Qt5 非作用域枚举挂到其作用域类上，兼容 Qt6 写法。"""
    for holder_name in dir(Qt):
        holder = getattr(Qt, holder_name)
        if not isinstance(holder, type):
            continue
        names = getattr(holder, "__members__", None)
        if not names:
            continue
        for member in names:
            try:
                val = getattr(holder, member)
            except Exception:                   # noqa: BLE001 - sip 枚举保护
                continue
            try:
                if not hasattr(holder, val.name):
                    setattr(holder, val.name, val)
            except (AttributeError, TypeError):
                pass
    # 个别模块级枚举别名
    alias = {
        "QDoubleValidator": [("StandardNotation", "Notation")],
        "QHeaderView": [("Stretch", "ResizeMode"), ("Fixed", "ResizeMode"),
                        ("Interactive", "ResizeMode"), ("ResizeToContents", "ResizeMode")],
        "QAbstractItemView": [("NoEditTriggers", "EditTrigger"),
                              ("NoSelection", "SelectionMode"),
                              ("SelectRows", "SelectionBehavior")],
        "QSizePolicy": [("Expanding", "Policy"), ("Preferred", "Policy"),
                        ("Fixed", "Policy"), ("Minimum", "Policy")],
        "QFrame": [("NoFrame", "Shape"), ("StyledPanel", "Shape"), ("Box", "Shape")],
        "QComboBox": [("AdjustToContents", "SizeAdjustPolicy")],
    }
    for cls_name, pairs in alias.items():
        cls = getattr(QtWidgets, cls_name, None) or getattr(QtGui, cls_name, None)
        if cls is None:
            continue
        for name, enum_name in pairs:
            e = getattr(cls, enum_name, None)
            if e is not None and hasattr(e, name) and not hasattr(cls, name):
                try:
                    setattr(cls, name, getattr(e, name))
                except (AttributeError, TypeError):
                    pass


if BINDING == "PyQt5":
    _scope_enums()
    # Qt6 写法补别名
    if not hasattr(Qt, "QueuedConnection"):
        Qt.QueuedConnection = Qt.ConnectionType.QueuedConnection
    if not hasattr(QtWidgets.QApplication, "setHighDpiScaleFactorRoundingPolicy"):
        QtWidgets.QApplication.setHighDpiScaleFactorRoundingPolicy = staticmethod(lambda *a, **k: None)
    if not hasattr(Qt, "HighDpiScaleFactorRoundingPolicy"):
        class _Rounding:
            PassThrough = 0
        Qt.HighDpiScaleFactorRoundingPolicy = _Rounding
    if not hasattr(QtWidgets.QApplication, "exec"):
        QtWidgets.QApplication.exec = QtWidgets.QApplication.exec_