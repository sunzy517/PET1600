# -*- coding: utf-8 -*-
"""EtherNet/IP（CIP Symbolic）驱动。

适用：下位机以 EtherNet/IP 显式报文开放变量（如汇川 CODESYS 控制器），
按变量符号名直接读写。地址仍用配置里的 address，映射到 symbol。
不支持仅组态隐式 I/O（assembly）而不开放符号访问的设备。
"""
from __future__ import annotations

from typing import Any, Dict, List

from .driver_base import ErrKind, ProtocolDriver, ReadResult, WriteResult, classify

_LATIN = ("latin-1", "latin1", "iso-8859-1", "latin")


def wire_symbol(name: str, encoding: str = "utf-8") -> str:
    """把符号名转成 cpppo 能原样还原字节的中间字符串。

    cpppo 在 parser.EPATH.produce() 里硬编码 `segval.encode('iso-8859-1')`，
    中文名会直接抛 UnicodeEncodeError（这与 PLC 是否支持中文无关，纯客户端限制）。
    这里先按目标编码取字节，再用 latin-1 解回 str：cpppo 随后按 latin-1 编码时，
    写上线缆的就是目标编码的原始字节，长度字段也自动正确。
    """
    if not name or encoding.lower() in _LATIN:
        return name
    try:
        raw = name.encode(encoding)
    except (UnicodeEncodeError, LookupError):
        return name
    if all(b < 0x80 for b in raw):        # 纯 ASCII 不必变换
        return name
    return raw.decode("iso-8859-1")


class EipDriver(ProtocolDriver):
    name = "eip"

    def __init__(self, ip: str, port: int = 44818, timeout_ms: int = 1000,
                 resolved=None, symbol_encoding: str = "utf-8"):
        self._ip = ip
        self._port = port
        self._timeout = timeout_ms / 1000.0
        self._conn = None
        self._enc = symbol_encoding or "utf-8"
        self._symbol: Dict[str, str] = {}
        self._dtype: Dict[str, str] = {}
        for t in (resolved or []):
            self._symbol[t.address] = t.symbol or t.address
            self._dtype[t.address] = t.dtype

    def connect(self) -> None:
        from cpppo.server.enip import client
        self._conn = client.connector(host=self._ip, port=self._port,
                                      timeout=self._timeout)
        self._conn.__enter__()

    def close(self) -> None:
        try:
            if self._conn is not None:
                self._conn.__exit__(None, None, None)
        except Exception:
            pass
        self._conn = None

    # ---- 读写 ----
    @staticmethod
    def _cip_type(dtype: str) -> str:
        return {"real": "REAL", "bool": "BOOL", "uint": "DINT", "int": "DINT"}.get(
            dtype.lower(), "DINT")

    @staticmethod
    def _scalar(val):
        if isinstance(val, (list, tuple)):
            return val[0] if val else None
        return val

    @staticmethod
    def _ok(sts) -> bool:
        return sts in (0, "success")

    def _run(self, operations: List[str]):
        from cpppo.server.enip import client
        ops = client.parse_operations(operations)
        return list(self._conn.synchronous(ops, timeout=self._timeout))

    def read_tags(self, addresses: List[str]) -> ReadResult:
        if self._conn is None:
            return ReadResult({}, ErrKind.CONN_LOST, "未连接")
        originals = [self._symbol.get(a, a) for a in addresses]
        symbols = [wire_symbol(s, self._enc) for s in originals]
        try:
            vals: Dict[str, Any] = {}
            for idx, _dsc, _req, _rpy, sts, val in self._run(symbols):
                addr = addresses[idx]
                if not self._ok(sts) or val is None:
                    return ReadResult({}, ErrKind.BAD_ADDRESS,
                                      "%s: %s" % (originals[idx], sts))
                v = self._scalar(val)
                vals[addr] = bool(v) if self._dtype.get(addr) == "bool" else float(v)
            orig_by_addr = dict(zip(addresses, originals))
            missing = [orig_by_addr.get(a, a) for a in addresses if a not in vals]
            if missing:
                return ReadResult({}, ErrKind.BAD_ADDRESS,
                                  "无返回(%d/%d): %s" % (len(missing), len(addresses),
                                                         ",".join(missing)))
            return ReadResult(vals, None)
        except Exception as e:
            return ReadResult({}, classify(e), str(e))

    def write_tag(self, address: str, value: Any, dtype: str) -> WriteResult:
        if self._conn is None:
            return WriteResult(False, ErrKind.CONN_LOST, "未连接")
        symbol = self._symbol.get(address, address)
        ctype = self._cip_type(dtype)
        if dtype.lower() == "bool":
            payload = 1 if value else 0
        elif ctype == "DINT":
            payload = int(value)
        else:
            payload = float(value)
        try:
            for _idx, _dsc, _req, _rpy, sts, _val in self._run(
                    ["%s=(%s)%s" % (wire_symbol(symbol, self._enc), ctype, payload)]):
                if not self._ok(sts):
                    return WriteResult(False, ErrKind.REJECTED,
                                       "%s: %s" % (symbol, sts))
            return WriteResult(True, None)
        except Exception as e:
            return WriteResult(False, classify(e), str(e))
