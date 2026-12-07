# -*- coding: utf-8 -*-
"""协议驱动抽象：只负责 地址<->值 与错误分类；重试/重连/轮询节奏在 worker。"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum, auto
from typing import Any, Dict, List, Optional


class ErrKind(Enum):
    TIMEOUT = auto()
    CONN_LOST = auto()
    REJECTED = auto()        # PLC/CIP 拒写（联锁、权限、状态不允许）
    BAD_ADDRESS = auto()
    TYPE_MISMATCH = auto()
    UNKNOWN = auto()


@dataclass(frozen=True)
class ReadResult:
    values: Dict[str, Any]
    error: Optional[ErrKind] = None
    detail: str = ""


@dataclass(frozen=True)
class WriteResult:
    ok: bool
    error: Optional[ErrKind] = None
    detail: str = ""


def classify(exc: Exception) -> ErrKind:
    if isinstance(exc, (TimeoutError,)):
        return ErrKind.TIMEOUT
    if isinstance(exc, (ConnectionError, OSError)):
        return ErrKind.CONN_LOST
    if isinstance(exc, PermissionError):
        return ErrKind.REJECTED
    if isinstance(exc, KeyError):
        return ErrKind.BAD_ADDRESS
    if isinstance(exc, (TypeError, ValueError)):
        return ErrKind.TYPE_MISMATCH
    return ErrKind.UNKNOWN


class ProtocolDriver(ABC):
    name = "base"

    @abstractmethod
    def connect(self) -> None: ...

    @abstractmethod
    def close(self) -> None: ...

    @abstractmethod
    def read_tags(self, addresses: List[str]) -> ReadResult:
        """一次读一组符号地址；实现内部决定批量或逐个。"""

    @abstractmethod
    def write_tag(self, address: str, value: Any, dtype: str) -> WriteResult: ...