# -*- coding: utf-8 -*-
"""入口：单实例锁 → 配置加载 → 驱动工厂 → 线程与窗口装配。"""
from __future__ import annotations

import sys
from pathlib import Path

import socket

if not __package__:                       # 以文件路径直接运行（python app/main.py）时
    import subprocess                     # 相对导入不成立，转为模块方式重启一次
    _root = Path(__file__).resolve().parent.parent
    raise SystemExit(subprocess.call(
        [sys.executable, "-m", "app.main", *sys.argv[1:]], cwd=str(_root)))

from .qtcompat import Qt, QTimer, QtWidgets
QApplication, QMessageBox = QtWidgets.QApplication, QtWidgets.QMessageBox

from .comm.comm_worker import CommWorker
from .comm.driver_base import ProtocolDriver
from .core.config_loader import ConfigError, load_config
from .core.event_log import APP_EXIT, APP_START, CONFIG_ERROR, EventLog
from .core.tag_model import build_resolved
from .ui.main_window import MainWindow

ROOT = (Path(sys.executable).resolve().parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent.parent)


def make_driver(cfg, resolved) -> ProtocolDriver:
    name = cfg.conn.driver
    if name == "sim":
        from .comm.driver_sim import SimDriver
        return SimDriver(resolved, cfg.ui.channels,
                         generic=(cfg.ui_mode == "panel"))
    if name == "eip":
        from .comm.driver_eip import EipDriver
        return EipDriver(cfg.conn.ip, cfg.conn.port, cfg.conn.timeout_ms, resolved,
                         symbol_encoding=cfg.conn.eip_symbol_encoding)
    if name == "modbus":
        from .comm.driver_modbus import ModbusDriver
        return ModbusDriver(cfg.conn.ip, cfg.conn.port, cfg.conn.unit_id,
                            cfg.conn.timeout_ms, cfg.conn.mb_md_base,
                            cfg.conn.mb_mx_base, cfg.conn.mb_word_order,
                            cfg.conn.mb_mx_mode)
    if name == "omron":
        from .comm.driver_omron import OmronDriver
        return OmronDriver(cfg.conn.ip, cfg.conn.port, cfg.conn.timeout_ms)
    if name == "ab":
        from .comm.driver_ab import AbDriver
        return AbDriver(cfg.conn.ip, cfg.conn.slot, cfg.conn.port, cfg.conn.timeout_ms)
    raise ConfigError("未知 driver: %s" % name)


def parse_args(argv):
    import argparse
    ap = argparse.ArgumentParser(description="等离子清洗电源操作界面")
    ap.add_argument("--sim", action="store_true", help="离线演示：进程内仿真 PLC，不连现场")
    ap.add_argument("--ip", help="覆盖配置中的 PLC 地址")
    ap.add_argument("--port", type=int, help="覆盖配置中的 PLC 端口")
    return ap.parse_known_args(argv)


def main() -> int:
    # 本机若 PySide6 损坏回退 PyQt5，两套 Qt DLL 同进程会冲突：
    # 用锁定绑定的干净子进程重启一次。
    import os
    import subprocess
    from . import qtcompat
    if qtcompat.BINDING == "PyQt5" and os.environ.get("HMI_QT_BINDING") != "PyQt5":
        env = dict(os.environ, HMI_QT_BINDING="PyQt5")
        return subprocess.call([sys.executable, "-m", "app.main"] + sys.argv[1:],
                               env=env, cwd=str(ROOT))
    args, _ = parse_args(sys.argv[1:])
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv[:1])
    app.setApplicationName("plasma_hmi")

    import os
    shot_mode = bool(os.environ.get("HMI_SHOT"))
    server = None                      # 保持引用直到进程退出
    if not shot_mode:
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            server.bind(("127.0.0.1", 51234))   # 单实例锁端口
            server.listen(1)
        except OSError:
            QMessageBox.warning(None, "提示", "等离子清洗电源界面已在运行，不允许双开。")
            return 0

    log = EventLog(ROOT / "logs")
    try:
        cfg = load_config(ROOT / "config")
    except ConfigError as e:
        log.ev(CONFIG_ERROR, detail=str(e))
        QMessageBox.critical(None, "配置错误", str(e))
        return 1

    if args.sim:
        cfg.conn.driver = "sim"
    if args.ip:
        cfg.conn.ip = args.ip
    if args.port:
        cfg.conn.port = args.port

    resolved = build_resolved(cfg.tags, cfg.ui.channels, cfg.ui.index_base)
    driver = make_driver(cfg, resolved)
    worker = CommWorker(driver, cfg, log)
    win = MainWindow(cfg, worker, log)

    qss_path = ROOT / "app" / "ui" / "style.qss"
    if not qss_path.exists():
        qss_path = Path(__file__).parent / "ui" / "style.qss"
    qss = qss_path.read_text(encoding="utf-8")
    app.setStyleSheet(qss)

    print("HMI_START mode=%s driver=%s tags=%d" % (cfg.ui_mode, cfg.conn.driver, len(cfg.tags)))
    log.ev(APP_START, detail="driver=%s channels=%d" % (cfg.conn.driver, cfg.ui.channels))
    worker.start()
    win.show()
    import os
    shot = os.environ.get("HMI_SHOT")
    if shot:
        if os.environ.get("HMI_SHOT_RUN"):
            if cfg.ui_mode == "panel":
                worker.submit_write("WR_清洗给定功率", 0, 12.5, "sv")
                worker.submit_write("WR_清洗给定电压", 0, 400.0, "sv")
                worker.submit_write("WR_清洗给定电流", 0, 30.0, "sv")
                worker.submit_write("WR_T1", 0, 80.0, "sv")
                worker.submit_write("Btn_清洗启动", 0, 1, "cmd")
            else:
                for ch in (0, 2):
                    worker.submit_write("sv_power", ch, 12.5, "sv")
                    worker.submit_write("run_cmd", ch, 1, "cmd")
        def _grab():
            win.grab().save(shot)
            print("SHOT_SAVED", shot)
            app.quit()
        QTimer.singleShot(int(os.environ.get("HMI_SHOT_DELAY_MS", "3000")), _grab)
    code = app.exec()
    worker.stop()
    worker.wait(2500)
    log.ev(APP_EXIT)
    log.close()
    return code


if __name__ == "__main__":
    sys.exit(main())