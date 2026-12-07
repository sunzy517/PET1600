# -*- coding: utf-8 -*-
"""变量定义 / 快照 / 状态字解码。界面只认语义名，地址全部来自配置。"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple


@dataclass
class TagDef:
    sem: str                      # 语义名，如 sv_power
    address: str                  # 地址模板，含 {ch}/{ch1}
    dtype: str = "real"           # real | uint | bool | raw_words
    access: str = "r"             # r | w | rw
    min: Optional[float] = None
    max: Optional[float] = None
    unit: str = ""
    decimals: int = 1
    debounce_ms: int = 400
    verify_tol: float = 0.05
    options: Dict[int, str] = field(default_factory=dict)
    value: Optional[int] = None   # 固定写入值（如 stop_cmd=0）
    confirm_tag: Optional[str] = None
    confirm_value: Optional[int] = None
    confirm_timeout_ms: int = 3000
    encoding: str = "enum"        # enum | bitmask
    enum_map: Dict[int, dict] = field(default_factory=dict)
    bitmask_rules: List[dict] = field(default_factory=list)
    raw_word_order: str = "ABCD"  # 仅 raw_words/网关模式生效
    # ---- schema2 面板式界面字段 ----
    label: str = ""               # 界面显示名（默认语义名）
    group: str = ""               # 功能分组
    role: str = "pv"              # pv | wr | ind | alm | btn
    on_label: str = "ON"
    off_label: str = "OFF"
    on_color: str = "#2e9e44"
    off_color: str = "#8a8f98"
    pulse_ms: int = 0             # btn 点动脉冲宽度（0=保持写入值）
    toggle: bool = False          # btn 为开关型：按一次写 1，再按写 0
    log_change: bool = False      # 值变化记入事件日志
    symbol: str = ""              # EtherNet/IP 符号名（空则用语义名）

    def resolve(self, ch: int, index_base: int = 0) -> str:
        return self.address.format(ch=ch + index_base, ch1=ch + 1)

    def resolve_symbol(self, ch: int, index_base: int = 0) -> str:
        tpl = self.symbol or self.sem
        return tpl.format(ch=ch + index_base, ch1=ch + 1)


@dataclass
class ResolvedTag:
    key: str          # "sv_power@0"
    sem: str
    ch: int
    address: str
    dtype: str
    spec: TagDef
    symbol: str = ""  # EtherNet/IP 符号名


@dataclass
class TagSnapshot:
    value: Any = None
    quality: str = "BAD"      # GOOD | BAD
    ts: float = 0.0

    def fresh(self, max_age_s: float) -> bool:
        return self.quality == "GOOD" and (time.monotonic() - self.ts) <= max_age_s


def decode_status(raw: Any, spec: TagDef) -> Tuple[str, str]:
    """U3：enum / bitmask 双模解码，未知值不崩溃。"""
    try:
        raw = int(raw)
    except (TypeError, ValueError):
        return ("无数据", "#8a8f98")
    if spec.encoding == "enum":
        m = spec.enum_map.get(raw)
        if m:
            return (m["label"], m["color"])
        return ("未知(%d)" % raw, "#b26a00")
    hit = [r for r in spec.bitmask_rules if raw & (1 << int(r["bit"]))]
    if not hit:
        return ("待机", "#8a8f98")
    top = max(hit, key=lambda r: r.get("priority", 0))
    return (top["label"], top["color"])


def build_resolved(tags: Dict[str, TagDef], channels: int,
                   index_base: int = 0) -> List[ResolvedTag]:
    out: List[ResolvedTag] = []
    for ch in range(channels):
        for sem, spec in tags.items():
            out.append(ResolvedTag(key="%s@%d" % (sem, ch), sem=sem, ch=ch,
                                   address=spec.resolve(ch, index_base),
                                   dtype=spec.dtype, spec=spec,
                                   symbol=spec.resolve_symbol(ch, index_base)))
    return out