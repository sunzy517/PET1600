# -*- coding: utf-8 -*-
"""事件日志页：环形缓冲表 + 类型过滤 + 导出 CSV。"""
from __future__ import annotations

import csv
from pathlib import Path
from typing import List

from ..qtcompat import Qt, QtWidgets
(QAbstractItemView, QComboBox, QFileDialog, QHBoxLayout, QLabel, QPushButton,
 QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget) = (
    QtWidgets.QAbstractItemView, QtWidgets.QComboBox, QtWidgets.QFileDialog,
    QtWidgets.QHBoxLayout, QtWidgets.QLabel, QtWidgets.QPushButton,
    QtWidgets.QTableWidget, QtWidgets.QTableWidgetItem, QtWidgets.QVBoxLayout,
    QtWidgets.QWidget)

from ..core.event_log import EventLog, kind_label

HEAD = ["时间", "类型", "通道", "变量", "旧值", "新值", "明细"]


class LogPage(QWidget):
    def __init__(self, log: EventLog, parent=None, show_title: bool = True):
        super().__init__(parent)
        self.log = log
        self._records: List[dict] = []
        root = QVBoxLayout(self)
        root.setContentsMargins(0 if not show_title else 10,
                                0 if not show_title else 8, 0, 0)
        root.setSpacing(4)
        self._toolbar = QWidget()
        top = QHBoxLayout(self._toolbar)
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)
        title = QLabel("事件日志（最近 500 条）")
        title.setObjectName("logTitle")
        title.setVisible(show_title)
        top.addWidget(title)
        if show_title:
            top.addStretch(1)
        else:
            top.addWidget(QLabel("过滤："))
        self._filter = QComboBox()
        self._filter.setObjectName("logFilter")
        self._filter.addItem("全部", "")
        for k in ("WRITE_OK", "WRITE_FAIL", "READBACK_MISMATCH", "CMD_CONFIRMED",
                  "CMD_TIMEOUT", "CONN_LOST", "CONN_RESTORED", "STATE_CHANGE",
                  "EXT_WRITE_SUSPECT"):
            self._filter.addItem(kind_label(k), k)
        self._filter.currentIndexChanged.connect(self._reload)
        top.addWidget(self._filter)
        exp = QPushButton("导出 CSV")
        exp.setObjectName("logExport")
        exp.clicked.connect(self._export)
        top.addWidget(exp)
        root.addWidget(self._toolbar)
        self._table = QTableWidget(0, len(HEAD))
        self._table.setObjectName("logTable")
        self._table.setHorizontalHeaderLabels(HEAD)
        self._table.verticalHeader().hide()
        self._table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self._table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self._table.horizontalHeader().setStretchLastSection(True)
        self._table.horizontalHeader().setHighlightSections(False)
        self._table.setShowGrid(False)
        self._table.setAlternatingRowColors(True)
        self._table.setColumnWidth(0, 182)
        self._table.setColumnWidth(1, 168)
        self._table.setColumnWidth(2, 56)
        self._table.setColumnWidth(3, 132)
        self._table.setColumnWidth(4, 96)
        self._table.setColumnWidth(5, 108)
        root.addWidget(self._table, 1)

    def row_count(self) -> int:
        return len(self._records)

    def toolbar_widget(self) -> QWidget:
        """抽出工具条，供外部（如日志抽屉头）复用。"""
        return self._toolbar

    def on_event(self, rec: dict):
        self._records.append(rec)
        self._records = self._records[-500:]
        if self._match(rec):
            self._append_row(rec)
            self._table.scrollToBottom()

    def _match(self, rec: dict) -> bool:
        want = self._filter.currentData()
        return not want or rec.get("kind") == want

    def _append_row(self, rec: dict):
        r = self._table.rowCount()
        self._table.insertRow(r)
        vals = [rec.get("ts", ""), kind_label(rec.get("kind", "")),
                "" if rec.get("ch") is None else str(rec["ch"] + 1),
                rec.get("sem", ""),
                "" if rec.get("old") is None else str(rec["old"]),
                "" if rec.get("new") is None else str(rec["new"]),
                rec.get("detail", "")]
        for c, v in enumerate(vals):
            it = QTableWidgetItem(v)
            if rec.get("kind") in ("WRITE_FAIL", "READBACK_MISMATCH", "CMD_TIMEOUT", "CONN_LOST"):
                it.setForeground(Qt.red)
            self._table.setItem(r, c, it)
        if self._table.rowCount() > 500:
            self._table.removeRow(0)

    def _reload(self):
        self._table.setRowCount(0)
        for rec in self._records:
            if self._match(rec):
                self._append_row(rec)

    def _export(self):
        path, _ = QFileDialog.getSaveFileName(self, "导出日志", "hmi_events.csv", "CSV (*.csv)")
        if not path:
            return
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(HEAD)
            for rec in self._records:
                w.writerow([rec.get("ts", ""), kind_label(rec.get("kind", "")), rec.get("ch"),
                            rec.get("sem", ""), rec.get("old"), rec.get("new"),
                            rec.get("detail", "")])