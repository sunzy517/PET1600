# -*- coding: utf-8 -*-
"""主窗口。

面板模式（当前默认）层级：
    顶部系统栏（品牌 / 通讯 / 模式 / 状态 / 时钟）
    报警横幅（有报警或通讯中断时出现）
    设备工作区（主设备通栏 + 辅设备并排）
    事件日志抽屉（可折叠）
    底部状态栏（驱动 / 站点 / 轮询 / 刷新 / 写权限）

通道模式保留原有顶栏 + 底部 F 键页签结构。"""
from __future__ import annotations

import os
from datetime import datetime

from ..qtcompat import Qt, QTimer, QtWidgets
(QCheckBox, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QMainWindow,
 QPushButton, QSplitter, QStackedWidget, QVBoxLayout, QWidget) = (
    QtWidgets.QCheckBox, QtWidgets.QFrame, QtWidgets.QGridLayout,
    QtWidgets.QGroupBox, QtWidgets.QHBoxLayout, QtWidgets.QLabel,
    QtWidgets.QMainWindow, QtWidgets.QPushButton, QtWidgets.QSplitter,
    QtWidgets.QStackedWidget, QtWidgets.QVBoxLayout, QtWidgets.QWidget)

from ..comm.comm_worker import CommWorker
from ..core.config_loader import AppConfig
from ..core.event_log import EventLog, kind_label
from .channel_table import ChannelTablePage
from .log_page import LogPage
from .panel_page import PanelPage


class MainWindow(QMainWindow):
    def __init__(self, cfg: AppConfig, worker: CommWorker, log: EventLog):
        super().__init__()
        self.cfg = cfg
        self.worker = worker
        self.log = log
        self._online = False
        self._alarm_ack = False
        self._log_open = True
        self.setWindowTitle(cfg.ui.title + "")
        self.resize(1440, 900)

        central = QWidget()
        central.setObjectName("central")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._panel_mode = (cfg.ui_mode == "panel")
        if self._panel_mode:
            root.addWidget(self._build_header())
        else:
            root.addWidget(self._build_topbar())

        self._banner = QLabel()
        self._banner.setObjectName("banner")
        self._banner.setAlignment(Qt.AlignCenter)
        if self._panel_mode:
            self._banner.setFixedHeight(26)
            self._banner.setText("报警信息：无报警")
            self._banner.setProperty("state", "ok")
        else:
            self._banner.hide()
        root.addWidget(self._banner)

        self._stack = QStackedWidget()
        self._log_page = LogPage(log, show_title=not self._panel_mode)
        if self._panel_mode:
            self._ch_page = PanelPage(cfg)
            self._stack.addWidget(self._ch_page)
            split = QSplitter(Qt.Vertical)
            split.setObjectName("mainSplit")
            split.setChildrenCollapsible(False)
            split.setHandleWidth(6)
            split.addWidget(self._stack)
            split.addWidget(self._build_log_dock())
            split.setStretchFactor(0, 1)
            split.setStretchFactor(1, 0)
            split.setSizes([430, 276])
            root.addWidget(split, 1)
        else:
            self._ch_page = ChannelTablePage(cfg)
            self._stack.addWidget(self._ch_page)
            self._stack.addWidget(self._log_page)
            root.addWidget(self._stack, 1)

        if worker.sim_driver() is not None and os.environ.get("HMI_SHOW_SIMBOX") == "1":
            root.addWidget(self._build_simbox())

        if self._panel_mode:
            root.addWidget(self._build_footer())
        else:
            root.addWidget(self._build_tabbar())

        # 信号连接
        worker.snapshot.connect(self._on_snapshot, Qt.QueuedConnection)
        worker.conn_state.connect(self._on_conn, Qt.QueuedConnection)
        worker.write_result.connect(self._on_write_result, Qt.QueuedConnection)
        worker.event.connect(self._on_event, Qt.QueuedConnection)
        self._ch_page.write_requested.connect(self._on_write_request)

        self._clock = QTimer(self)
        self._clock.timeout.connect(self._tick_clock)
        self._clock.start(500)
        self._tick_clock()

    # ---------- 顶部系统栏（面板模式） ----------
    def _build_header(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("appHeader")
        bar.setFixedHeight(42)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(14, 0, 14, 0)
        lay.setSpacing(12)

        title = QLabel(self.cfg.ui.title)
        title.setObjectName("appTitle")
        lay.addWidget(title)
        lay.addStretch(1)

        clockbox = QVBoxLayout()
        clockbox.setSpacing(0)
        self._time_lbl = QLabel()
        self._time_lbl.setObjectName("clockTime")
        self._date_lbl = QLabel()
        self._date_lbl.setObjectName("clockDate")
        self._time_lbl.setAlignment(Qt.AlignRight)
        self._date_lbl.setAlignment(Qt.AlignRight)
        clockbox.addWidget(self._time_lbl)
        clockbox.addWidget(self._date_lbl)
        lay.addLayout(clockbox)
        return bar

    # ---------- 底部状态栏（面板模式） ----------
    def _build_footer(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("statusFooter")
        bar.setFixedHeight(30)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(14, 0, 14, 0)
        lay.setSpacing(18)

        conn = QWidget()
        ch = QHBoxLayout(conn)
        ch.setContentsMargins(0, 0, 0, 0)
        ch.setSpacing(6)
        self._ft_conn_led = QLabel()
        self._ft_conn_led.setObjectName("led")
        self._ft_conn_led.setProperty("quality", "BAD")
        cap = QLabel("通讯")
        cap.setObjectName("footCaption")
        self._ft_conn_text = QLabel("中断")
        self._ft_conn_text.setObjectName("footValue")
        ch.addWidget(self._ft_conn_led)
        ch.addWidget(cap)
        ch.addWidget(self._ft_conn_text)
        lay.addWidget(conn)

        endpoint = "仿真" if self.cfg.conn.driver == "sim" else \
            "%s:%s" % (self.cfg.conn.ip, self.cfg.conn.port)
        driver_label = {"sim": "仿真", "eip": "EtherNet/IP",
                        "modbus": "Modbus TCP", "omron": "欧姆龙", "ab": "AB"}
        items = [("驱动", driver_label.get(self.cfg.conn.driver,
                                           self.cfg.conn.driver)),
                 ("站点", endpoint),
                 ("轮询", "%d 毫秒" % self.cfg.conn.poll_ms),
                 ("刷新", "--:--:--"),
                 ("写操作", "禁止")]
        self._foot_values = []
        for caption, value in items:
            box, val = self._footer_item(caption, value)
            lay.addWidget(box)
            self._foot_values.append(val)
        self._ft_refresh_v = self._foot_values[3]
        self._ft_write_v = self._foot_values[4]
        lay.addStretch(1)
        return bar

    def _footer_item(self, caption: str, value: str):
        box = QWidget()
        h = QHBoxLayout(box)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        c = QLabel(caption)
        c.setObjectName("footCaption")
        v = QLabel(value)
        v.setObjectName("footValue")
        h.addWidget(c)
        h.addWidget(v)
        return box, v

    # ---------- 事件日志抽屉（面板模式） ----------
    def _build_log_dock(self) -> QWidget:
        dock = QWidget()
        dock.setObjectName("logDock")
        lay = QVBoxLayout(dock)
        lay.setContentsMargins(12, 0, 12, 8)
        lay.setSpacing(4)

        head = QWidget()
        head.setObjectName("logDockHeader")
        head.setFixedHeight(34)
        hl = QHBoxLayout(head)
        hl.setContentsMargins(8, 0, 8, 0)
        hl.setSpacing(10)
        self._log_toggle = QPushButton("▾ 事件日志")
        self._log_toggle.setObjectName("logToggle")
        self._log_toggle.setCheckable(True)
        self._log_toggle.setChecked(True)
        self._log_toggle.setProperty("open", "true")
        self._log_toggle.clicked.connect(self._toggle_log)
        self._log_latest = QLabel("暂无事件")
        self._log_latest.setObjectName("logLatest")
        hl.addWidget(self._log_toggle)
        hl.addWidget(self._log_latest, 1)
        self._log_count = QLabel("0 条")
        self._log_count.setObjectName("footValue")
        hl.addWidget(self._log_count)
        hl.addWidget(self._log_page.toolbar_widget())
        lay.addWidget(head)

        self._log_page.setMinimumHeight(80)
        lay.addWidget(self._log_page)
        return dock

    def _toggle_log(self):
        self._log_open = self._log_toggle.isChecked()
        self._log_page.setVisible(self._log_open)
        self._log_toggle.setText(("▾ " if self._log_open else "▸ ") + "事件日志")
        self._log_toggle.setProperty("open", "true" if self._log_open else "false")
        self._log_toggle.style().unpolish(self._log_toggle)
        self._log_toggle.style().polish(self._log_toggle)

    # ---------- 通道模式顶栏 ----------
    def _build_topbar(self) -> QWidget:
        bar = QWidget()
        bar.setObjectName("topbar")
        bar.setFixedHeight(112)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(14, 6, 14, 6)
        lay.setSpacing(14)

        brandbox = QVBoxLayout()
        b = QLabel(self.cfg.ui.brand)
        b.setObjectName("brand")
        s = QLabel(self.cfg.ui.brand_sub)
        s.setObjectName("brandSub")
        brandbox.addWidget(b)
        brandbox.addWidget(s)
        lay.addLayout(brandbox)

        # 报警条：时间/确认状态/报警信息
        alarm = QGridLayout()
        alarm.setSpacing(1)
        for c, txt in enumerate(("时间", "确认状态", "报警信息")):
            h = QLabel(txt)
            h.setObjectName("alarmHead")
            h.setAlignment(Qt.AlignCenter)
            h.setFixedHeight(26)
            alarm.addWidget(h, 0, c)
        self._al_time = QLabel("--:--:--")
        self._al_ack = QLabel("未确认")
        self._al_msg = QLabel("无报警")
        for w in (self._al_time, self._al_ack, self._al_msg):
            w.setObjectName("alarmCell")
        self._al_msg.setObjectName("alarmText")
        self._al_time.setFixedWidth(110)
        self._al_ack.setFixedWidth(86)
        self._al_msg.setMinimumWidth(360)
        self._al_time.setAlignment(Qt.AlignCenter)
        self._al_ack.setAlignment(Qt.AlignCenter)
        alarm.addWidget(self._al_time, 1, 0)
        alarm.addWidget(self._al_ack, 1, 1)
        alarm.addWidget(self._al_msg, 1, 2)
        self._ack_btn = QPushButton("确认")
        self._ack_btn.setObjectName("ackBtn")
        self._ack_btn.clicked.connect(self._ack_alarm)
        alarm.addWidget(self._ack_btn, 0, 3, 2, 1)
        lay.addLayout(alarm, 1)

        lay.addStretch(1)

        # PLC 指示灯
        plcbox = QGridLayout()
        plcbox.setSpacing(4)
        self._plc1_led = QLabel()
        self._plc1_led.setObjectName("led")
        self._plc1_led.setProperty("quality", "BAD")
        self._plc2_led = QLabel()
        self._plc2_led.setObjectName("led")
        self._plc2_led.setProperty("quality", "BAD")
        l1 = QLabel("PLC1")
        l1.setObjectName("plcLabel")
        l2 = QLabel("新电源PLC")
        l2.setObjectName("plcLabel")
        plcbox.addWidget(l1, 0, 0)
        plcbox.addWidget(self._plc1_led, 0, 1)
        plcbox.addWidget(l2, 1, 0)
        plcbox.addWidget(self._plc2_led, 1, 1)
        lay.addLayout(plcbox)

        clockbox = QVBoxLayout()
        self._time_lbl = QLabel()
        self._time_lbl.setObjectName("clockTime")
        self._date_lbl = QLabel()
        self._date_lbl.setObjectName("clockDate")
        self._time_lbl.setAlignment(Qt.AlignRight)
        self._date_lbl.setAlignment(Qt.AlignRight)
        clockbox.addWidget(self._time_lbl)
        clockbox.addWidget(self._date_lbl)
        lay.addLayout(clockbox)
        return bar

    def _tick_clock(self):
        now = datetime.now()
        self._time_lbl.setText(now.strftime("%H:%M:%S"))
        self._date_lbl.setText(now.strftime("%Y/%m/%d"))

    # ---------- 底部页签（通道模式） ----------
    def _build_tabbar(self) -> QWidget:
        bar = QWidget()
        bar.setFixedHeight(54)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(1)
        names = [("电源曲线图\nF1", False), ("生产总线图\nF2", False),
                 ("等离子电源\nF3", True), ("过程参数表\nF4", False),
                 ("事件日志\nF5", True), ("操作说明\nF7", False),
                 ("报警信息\nF8", False), ("系统操作\nF10", False)]
        self._tabs = []
        for text, enabled in names:
            btn = QPushButton(text)
            btn.setObjectName("pageTab")
            btn.setCheckable(True)
            btn.setEnabled(enabled)
            if not enabled:
                btn.setToolTip("预留页签：后续设备功能扩展位")
            btn.clicked.connect(lambda checked, b=btn: self._on_tab(b))
            lay.addWidget(btn, 1)
            self._tabs.append(btn)
        self._tabs[2].setChecked(True)
        return bar

    def _on_tab(self, btn: QPushButton):
        idx = self._tabs.index(btn)
        for i, b in enumerate(self._tabs):
            b.setChecked(i == idx)
        if idx == 2:
            self._stack.setCurrentIndex(0)
        elif idx == 4:
            self._stack.setCurrentIndex(1)

    # ---------- 仿真调试面板 ----------
    def _build_simbox(self) -> QWidget:
        box = QGroupBox("仿真调试 · 仅 driver=sim 时显示，现场真驱动自动隐藏")
        box.setObjectName("simBox")
        lay = QHBoxLayout(box)
        lay.setContentsMargins(12, 10, 12, 6)
        lay.setSpacing(14)
        self._sim_conn = QCheckBox("PLC 在线")
        self._sim_conn.setChecked(True)
        self._sim_conn.toggled.connect(lambda on: self.worker.sim_driver().set_online(on))
        self._sim_reject = QCheckBox("拒绝写入")
        self._sim_reject.toggled.connect(lambda on: self.worker.sim_driver().set_reject(on))
        self._sim_mis = QCheckBox("回读偏差+0.5")
        self._sim_mis.toggled.connect(self._sim_offset)
        if self._panel_mode:
            self._sim_fault = QCheckBox("清洗故障")
            self._sim_fault.toggled.connect(
                lambda on: self.worker.sim_driver().set_forced_bool("%MX1016.6", on))
            self._sim_oc = QCheckBox("清洗过流")
            self._sim_oc.toggled.connect(
                lambda on: self.worker.sim_driver().set_forced_bool("%MX1015.7", on))
            ext = QPushButton("外部改写给定功率=9.9")
            ext.setObjectName("simBtn")
            ext.clicked.connect(lambda: self.worker.sim_driver().inject_external_write("%MD454", 9.9))
            widgets = (self._sim_conn, self._sim_reject, self._sim_mis,
                       self._sim_fault, self._sim_oc, ext)
        else:
            self._sim_fault = QCheckBox("1#通道故障")
            self._sim_fault.toggled.connect(
                lambda on: self.worker.sim_driver().set_status_override(0, 2 if on else 0))
            ext = QPushButton("注入外部改写(2#SV=9.9)")
            ext.setObjectName("simBtn")
            ext.clicked.connect(self._sim_ext)
            widgets = (self._sim_conn, self._sim_reject, self._sim_mis, self._sim_fault, ext)
        for w in widgets:
            lay.addWidget(w)
        lay.addStretch(1)
        return box

    def _sim_offset(self, on: bool):
        drv = self.worker.sim_driver()
        for t in self.worker.resolved:
            hit = (t.spec.role == "wr") if self._panel_mode else (t.sem == "sv_power")
            if hit:
                drv.set_readback_offset(t.address, 0.5 if on else 0.0)

    def _sim_ext(self):
        drv = self.worker.sim_driver()
        for t in self.worker.resolved:
            if t.sem == "sv_power" and t.ch == 1:
                drv.inject_external_write(t.address, 9.9)

    # ---------- 槽 ----------
    def _on_write_request(self, sem: str, ch: int, value, kind: str):
        if not self._online:
            return
        spec = self.cfg.tags.get(sem)
        if spec is not None and kind == "sv":
            lo = spec.min if spec.min is not None else float("-inf")
            hi = spec.max if spec.max is not None else float("inf")
            if not (lo <= float(value) <= hi):
                self._toast("越界：%g 不在 %g~%g 内，未下发" % (value, lo, hi))
                return
        self.worker.submit_write(sem, ch, value, kind)

    def _on_snapshot(self, snap: dict):
        self._ch_page.on_snapshot(snap, self._online)
        if self._panel_mode:
            self._ft_refresh_v.setText(datetime.now().strftime("%H:%M:%S"))

    def _set_led(self, led: QLabel, quality: str):
        led.setProperty("quality", quality)
        led.style().unpolish(led)
        led.style().polish(led)

    def _on_conn(self, state: str):
        self._online = (state == "ONLINE")
        self._ch_page.set_write_enabled(self._online)
        self._ch_page.on_conn(state)
        q = "GOOD" if self._online else "BAD"
        if self._panel_mode:
            self._set_led(self._ft_conn_led, q)
            self._ft_conn_text.setText({"ONLINE": "在线", "OFFLINE": "中断",
                                        "CONNECTING": "重连中"}.get(state, state))
            self._ft_write_v.setText("允许" if self._online else "禁止")
            if self._online:
                self._set_alarm("无报警")
            else:
                self._set_alarm("通讯中断：写操作已禁用，自动重连中")
            return
        led = self._plc2_led
        self._set_led(led, q)
        if self._online:
            self._banner.hide()
            self._set_alarm("无报警")
            self._alarm_ack = True
            self._al_ack.setText("已确认")
        else:
            self._banner.setText("通讯中断：所有写操作已禁用，自动重连中…")
            self._banner.show()
            self._set_alarm("通讯中断：写操作已禁用，自动重连中", unack=True)

    def _on_write_result(self, res: dict):
        self._ch_page.on_write_result(res)
        phase = res.get("phase")
        spec = self.cfg.tags.get(res.get("sem", ""))
        name = spec.label if spec else res.get("sem", "")
        if self._panel_mode:
            if phase == "MISMATCH":
                self._set_alarm("%s 回读不一致（%s）" % (name, res.get("detail", "")), unack=True)
                self._toast("回读不一致，未自动重写；请检查后重试")
            elif phase == "FAIL":
                self._set_alarm("%s 写入被拒绝：%s" % (name, res.get("detail", "")), unack=True)
                self._toast("写入被拒绝：%s" % res.get("detail", ""))
            elif phase == "TIMEOUT":
                self._set_alarm("%s 命令未获状态位确认" % name, unack=True)
                self._toast("命令超时：状态位未确认，请检查 PLC")
            elif phase == "CONFIRMED":
                self._toast("%s 命令已确认" % name)
            return
        if phase == "MISMATCH":
            self._set_alarm("%d#通道 %s 回读不一致（%s）" %
                            (res["ch"] + 1, res["sem"], res.get("detail", "")), unack=True)
            self._toast("回读不一致，未自动重写；请检查后重试")
        elif phase == "FAIL":
            self._set_alarm("%d#通道写入被拒绝：%s" %
                            (res["ch"] + 1, res.get("detail", "")), unack=True)
            self._toast("写入被拒绝：%s" % res.get("detail", ""))
        elif phase == "TIMEOUT":
            self._set_alarm("%d#通道命令未获状态位确认" % (res["ch"] + 1), unack=True)
            self._toast("命令超时：状态位未确认，请检查 PLC")
        elif phase == "CONFIRMED":
            self._toast("%d#通道命令已确认" % (res["ch"] + 1))

    def _on_event(self, rec: dict):
        self._log_page.on_event(rec)
        if self._panel_mode:
            ts = rec.get("ts", "")
            self._log_latest.setText("%s   %s   %s" % (
                ts[11:19] if len(ts) >= 19 else ts,
                kind_label(rec.get("kind", "")), rec.get("sem", "")))
            self._log_latest.setToolTip(rec.get("detail", ""))
            self._log_count.setText("%d 条" % self._log_page.row_count())
        kind = rec.get("kind")
        if self._panel_mode:
            if kind == "CONN_LOST":
                return
            if kind == "POLL_ERROR":
                self._set_alarm("变量读取失败：%s" % (rec.get("detail", "") or "未知原因"),
                                unack=True)
                return
            if kind in ("WRITE_FAIL", "READBACK_MISMATCH", "CMD_TIMEOUT"):
                return
            if kind == "STATE_CHANGE" and rec.get("sem", "").startswith("Alm_") and rec.get("new"):
                sem = rec.get("sem", "")
                spec = self.cfg.tags.get(sem)
                self._set_alarm(spec.label if spec else sem, unack=True)
            return
        if kind == "STATE_CHANGE" and rec.get("new") == "故障":
            self._set_alarm("%d#通道故障" % (rec["ch"] + 1), unack=True)
        elif kind == "EXT_WRITE_SUSPECT":
            self._set_alarm("%d#通道设定值疑似被外部改写" % (rec["ch"] + 1), unack=True)
        elif kind == "STATE_CHANGE" and rec.get("sem", "").startswith("Alm_") and rec.get("new"):
            self._set_alarm("%s：%s" % (rec.get("sem"), rec.get("new")), unack=True)

    def _set_alarm(self, msg: str, unack: bool = False):
        if self._panel_mode:
            if msg == "无报警":
                self._banner.setText("报警信息：无报警")
                self._banner.setProperty("state", "ok")
            else:
                self._banner.setText("报警信息：%s    %s" % (
                    datetime.now().strftime("%H:%M:%S"), msg))
                self._banner.setProperty("state", "alarm")
            self._banner.style().unpolish(self._banner)
            self._banner.style().polish(self._banner)
            return
        self._al_msg.setText(msg)
        self._al_time.setText(datetime.now().strftime("%H:%M:%S"))
        if unack:
            self._alarm_ack = False
        self._al_ack.setText("已确认" if self._alarm_ack else "未确认")

    def _ack_alarm(self):
        self._alarm_ack = True
        self._al_ack.setText("已确认")

    def _toast(self, text: str):
        if getattr(self, "_toast_lbl", None) is None:
            self._toast_lbl = QLabel(self)
            self._toast_lbl.setObjectName("toast")
            self._toast_timer = QTimer(self)
            self._toast_timer.setSingleShot(True)
            self._toast_timer.timeout.connect(self._toast_lbl.hide)
        self._toast_lbl.setText(text)
        self._toast_lbl.adjustSize()
        self._toast_lbl.move((self.width() - self._toast_lbl.width()) // 2,
                             self.height() - 120)
        self._toast_lbl.show()
        self._toast_lbl.raise_()
        self._toast_timer.start(2600)

    def closeEvent(self, e):
        self.worker.stop()
        self.worker.wait(2500)
        self.log.close()
        super().closeEvent(e)
