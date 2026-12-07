# -*- coding: utf-8 -*-
"""配置加载与校验（N5：改地址/量程/状态编码/通道数只改 YAML）。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List

import yaml

from .tag_model import TagDef


class ConfigError(Exception):
    pass


@dataclass
class ConnCfg:
    driver: str = "sim"                 # sim | omron | ab | modbus
    ip: str = "192.168.0.88"
    port: int = 502
    slot: int = 0
    timeout_ms: int = 1000
    poll_ms: int = 250
    ui_refresh_ms: int = 250
    reconnect_backoff_s: List[float] = field(default_factory=lambda: [1, 2, 4, 8, 10])
    fail_poll_threshold: int = 2
    poll_groups: int = 1
    heartbeat_enable: bool = True
    unit_id: int = 1                    # modbus 从站号
    mb_md_base: int = 0                 # %MD n -> 保持寄存器 mb_md_base+2n（待 PLC 确认）
    mb_mx_base: int = 0                 # %MX b.x -> 保持寄存器 mb_mx_base+b 的第 x 位
    mb_word_order: str = "ABCD"         # REAL 双字序：ABCD|CDAB
    mb_mx_mode: str = "word"            # %MX 映射：word=寄存器 b 的位 x；byte=字节折算
    eip_symbol_encoding: str = "utf-8"  # CIP 符号名上线缆的编码：utf-8（中文变量名）| iso-8859-1


@dataclass
class UiCfg:
    title: str = "等离子清洗电源系统"
    brand: str = "GVAC"
    brand_sub: str = "GOLDSTONE VACUUM"
    channels: int = 4
    index_base: int = 0
    targets: List[str] = field(default_factory=lambda: ["靶材1", "靶材2", "靶材3", "靶材4"])
    columns: List[dict] = field(default_factory=list)


@dataclass
class UiCfg2:
    mode: str = "channels"              # channels | panel
    title: str = "等离子清洗电源系统"
    groups: List[dict] = field(default_factory=list)


@dataclass
class AppConfig:
    conn: ConnCfg
    ui: UiCfg
    tags: Dict[str, TagDef]
    heartbeat_address: str = "HmiHeartbeat"
    ui_mode: str = "channels"
    groups: List[dict] = field(default_factory=list)


def _tagdef(sem: str, d: dict) -> TagDef:
    if not isinstance(d, dict) or "address" not in d:
        raise ConfigError("variables.yaml: 标签 %s 缺少 address" % sem)
    t = TagDef(sem=sem, address=str(d["address"]))
    t.dtype = d.get("dtype", "real")
    t.access = d.get("access", "r")
    if t.access not in ("r", "w", "rw"):
        raise ConfigError("variables.yaml: %s access 非法: %s" % (sem, t.access))
    t.min = d.get("min")
    t.max = d.get("max")
    if t.min is not None and t.max is not None and t.min > t.max:
        raise ConfigError("variables.yaml: %s 量程 min>max" % sem)
    t.unit = d.get("unit", "")
    t.decimals = int(d.get("decimals", 1))
    t.debounce_ms = int(d.get("debounce_ms", 400))
    t.verify_tol = float(d.get("verify_tol", 0.05))
    t.options = {int(k): str(v) for k, v in (d.get("options") or {}).items()}
    t.value = d.get("value")
    t.confirm_tag = d.get("confirm_tag")
    t.confirm_value = d.get("confirm_value")
    t.confirm_timeout_ms = int(d.get("confirm_timeout_ms", 3000))
    t.encoding = d.get("encoding", "enum")
    t.enum_map = {int(k): v for k, v in (d.get("enum_map") or {}).items()}
    t.bitmask_rules = list(d.get("bitmask_rules") or [])
    t.raw_word_order = d.get("raw_word_order", "ABCD")
    t.label = d.get("label", "") or sem
    t.group = d.get("group", "")
    t.role = d.get("role", "pv")
    t.on_label = d.get("on_label", "ON")
    t.off_label = d.get("off_label", "OFF")
    t.on_color = d.get("on_color", "#2e9e44")
    t.off_color = d.get("off_color", "#8a8f98")
    t.pulse_ms = int(d.get("pulse_ms", 0))
    t.log_change = bool(d.get("log_change", False))
    t.toggle = bool(d.get("toggle", False))
    t.symbol = str(d.get("symbol", "") or "")
    return t


def load_config(cfg_dir: Path) -> AppConfig:
    cfg_dir = Path(cfg_dir)
    try:
        conn_raw = yaml.safe_load((cfg_dir / "connection.yaml").read_text(encoding="utf-8")) or {}
        var_raw = yaml.safe_load((cfg_dir / "variables.yaml").read_text(encoding="utf-8")) or {}
    except FileNotFoundError as e:
        raise ConfigError("缺少配置文件: %s" % e.filename)
    except yaml.YAMLError as e:
        raise ConfigError("YAML 语法错误: %s" % e)

    conn = ConnCfg()
    for k, v in conn_raw.items():
        if hasattr(conn, k):
            setattr(conn, k, v)
    if conn.driver not in ("sim", "eip", "omron", "ab", "modbus"):
        raise ConfigError("connection.yaml: driver 必须为 sim/eip/omron/ab/modbus")
    if not (50 <= conn.poll_ms <= 2000):
        raise ConfigError("connection.yaml: poll_ms 应在 50~2000")
    if conn.mb_mx_mode not in ("word", "byte"):
        raise ConfigError("connection.yaml: mb_mx_mode 必须为 word 或 byte")

    ui = UiCfg()
    schema = int(var_raw.get("schema_version", 1))
    groups: List[dict] = []
    mode = "channels"
    if schema >= 2:
        mode = "panel"
        ui.channels = 1
        ui.title = var_raw.get("title", ui.title)
        groups = list(var_raw.get("groups") or [])
        if not groups:
            raise ConfigError("variables.yaml: schema2 需要 groups")
    else:
        ui.channels = int(var_raw.get("channels", 4))
        ui.index_base = int(var_raw.get("index_base", 0))
        if not (1 <= ui.channels <= 32):
            raise ConfigError("variables.yaml: channels 应在 1~32")
        layout = var_raw.get("layout") or {}
        ui.title = layout.get("title", ui.title)
        ui.brand = layout.get("brand", ui.brand)
        ui.brand_sub = layout.get("brand_sub", ui.brand_sub)
        if layout.get("targets"):
            ui.targets = list(layout["targets"])
        ui.columns = list(layout.get("columns") or [])

    tags_raw = var_raw.get("tags") or {}
    if not tags_raw:
        raise ConfigError("variables.yaml: tags 为空")
    tags = {sem: _tagdef(sem, d) for sem, d in tags_raw.items()}
    if schema >= 2:
        seen = set()
        for sem, t in tags.items():
            if t.address in seen:
                raise ConfigError("variables.yaml: 地址重复 %s" % t.address)
            seen.add(t.address)
            if t.group and t.group not in [g.get("id") for g in groups]:
                raise ConfigError("variables.yaml: %s 的 group 未定义: %s" % (sem, t.group))
    else:
        for need in ("sv_power", "act_power", "status", "run_cmd"):
            if need not in tags:
                raise ConfigError("variables.yaml: 缺少必需语义标签 %s" % need)

    hb = var_raw.get("heartbeat") or {}
    return AppConfig(conn=conn, ui=ui, tags=tags,
                     heartbeat_address=hb.get("address", "HmiHeartbeat"),
                     ui_mode=mode, groups=groups)