# -*- coding: utf-8 -*-
"""Modbus TCP 驱动（pymodbus 3.x）。

地址映射（基址由 connection.yaml 配置，现场以 PLC 变量表为准）：
  %MD n      -> 保持寄存器 md_base + 2n，REAL 占 2 个寄存器，字序 word_order
  %MX b.x    -> 保持寄存器 mx_base + b 的第 x 位（读改写，只动目标位）

兼容性：pymodbus 3.6~3.9 用 slave=，3.16+ 改用 device_id=；按已装版本的
方法签名自动选择。超时在旧版返回 ModbusIOException 对象、新版直接抛出，
两种都归类为链路故障（CONN_LOST），由 worker 统一重连。

本驱动只做地址<->值；轮询/重连/回读校验在 worker。
"""
from __future__ import annotations

import inspect
import re
import struct
import threading
from typing import Any, Dict, List, Tuple

from .driver_base import ErrKind, ProtocolDriver, ReadResult, WriteResult

try:  # pymodbus 只有 modbus 模式需要；缺失时不影响 --sim 启动
    from pymodbus.exceptions import ModbusException
except ImportError:  # pragma: no cover - 打包环境一定装有 pymodbus
    ModbusException = Exception  # type: ignore[assignment,misc]

_MD = re.compile(r"^%MD(\d+)$")
_MX = re.compile(r"^%MX(\d+)\.(\d+)$")


class _BadAddress(Exception):
    """PLC 回了 Modbus 异常码（地址非法/功能不支持）——链路是通的。"""


class ModbusDriver(ProtocolDriver):
    name = "modbus"

    def __init__(self, ip: str, port: int = 502, unit_id: int = 1,
                 timeout_ms: int = 1000, md_base: int = 0, mx_base: int = 0,
                 word_order: str = "ABCD", mx_mode: str = "word"):
        self._ip, self._port, self._unit = ip, port, unit_id
        self._timeout = timeout_ms / 1000.0
        self._md_base, self._mx_base = md_base, mx_base
        self._word_order = word_order
        self._mx_mode = mx_mode
        self._client = None
        self._unit_kw = "slave"            # connect() 里按 pymodbus 版本改写
        self._lock = threading.Lock()      # 位写读改写保护

    # ---- 地址换算 ----
    def _hr_of_md(self, n: int) -> int:
        return self._md_base + 2 * n

    def _hr_bit_of_mx(self, b: int, x: int) -> Tuple[int, int]:
        if self._mx_mode == "byte":      # 字节 b -> 字 b//2，位 (b%2)*8+x（汇川默认 M 区）
            return self._mx_base + b // 2, (b % 2) * 8 + x
        return self._mx_base + b, x      # 字 b 的第 x 位（自定义映射）

    # word_order: ABCD = 低字在前（汇川/CODESYS 默认内存布局）；CDAB = 高字在前
    def _encode_real(self, v: float) -> List[int]:
        b = struct.pack("<f", float(v))
        r0 = b[0] | (b[1] << 8)
        r1 = b[2] | (b[3] << 8)
        return [r0, r1] if self._word_order != "CDAB" else [r1, r0]

    def _decode_real(self, regs: List[int]) -> float:
        r0, r1 = regs[0], regs[1]
        if self._word_order == "CDAB":
            r0, r1 = r1, r0
        b = bytes([r0 & 0xFF, (r0 >> 8) & 0xFF, r1 & 0xFF, (r1 >> 8) & 0xFF])
        return struct.unpack("<f", b)[0]

    # ---- 协议接口 ----
    def connect(self) -> None:
        from pymodbus.client import ModbusTcpClient
        params = inspect.signature(
            ModbusTcpClient.read_holding_registers).parameters
        self._unit_kw = "device_id" if "device_id" in params else "slave"
        extra = {}
        if "retries" in inspect.signature(ModbusTcpClient.__init__).parameters:
            extra["retries"] = 0           # 超时立即返回，重连节奏交给 worker
        client = ModbusTcpClient(self._ip, port=self._port,
                                 timeout=self._timeout, **extra)
        if not client.connect():
            try:
                client.close()
            except Exception:
                pass
            raise ConnectionError("Modbus TCP 连接失败 %s:%d"
                                  % (self._ip, self._port))
        self._client = client

    def close(self) -> None:
        try:
            if self._client is not None:
                self._client.close()
        except Exception:
            pass
        self._client = None

    def _call(self, name: str, *args, **kwargs):
        """统一带上从站号，并把 pymodbus 的异常/空响应归一成 Python 异常。"""
        if self._client is None:
            raise ConnectionError("Modbus 未连接")
        kwargs[self._unit_kw] = self._unit
        try:
            rr = getattr(self._client, name)(*args, **kwargs)
        except ModbusException as e:          # 3.10+：超时/IO 错误直接抛
            raise ConnectionError(str(e)) from e
        if rr is None:
            raise ConnectionError("Modbus 无响应")
        if rr.isError():
            # ExceptionResponse 带 exception_code；ModbusIOException 没有
            if getattr(rr, "exception_code", None) is not None:
                raise _BadAddress("Modbus 异常响应: %s" % rr)
            raise ConnectionError("Modbus 通讯失败: %s" % rr)
        return rr

    def _read_regs(self, start: int, count: int) -> List[int]:
        rr = self._call("read_holding_registers", start, count=count)
        regs = list(rr.registers or [])
        if len(regs) < count:
            raise ConnectionError("Modbus 返回寄存器不足: %d<%d" % (len(regs), count))
        return regs

    def read_tags(self, addresses: List[str]) -> ReadResult:
        try:
            out: Dict[str, Any] = {}
            for a in addresses:
                m = _MD.match(a)
                if m:
                    regs = self._read_regs(self._hr_of_md(int(m.group(1))), 2)
                    out[a] = self._decode_real(regs)
                    continue
                m = _MX.match(a)
                if m:
                    hr, bit = self._hr_bit_of_mx(int(m.group(1)), int(m.group(2)))
                    regs = self._read_regs(hr, 1)
                    out[a] = bool(regs[0] & (1 << bit))
                    continue
                return ReadResult({}, ErrKind.BAD_ADDRESS, a)
            return ReadResult(out, None)
        except _BadAddress as e:
            return ReadResult({}, ErrKind.BAD_ADDRESS, str(e))
        except (ConnectionError, OSError, TimeoutError) as e:
            return ReadResult({}, ErrKind.CONN_LOST, str(e))
        except Exception as e:                       # noqa: BLE001
            return ReadResult({}, ErrKind.UNKNOWN, str(e))

    def write_tag(self, address: str, value: Any, dtype: str) -> WriteResult:
        try:
            m = _MD.match(address)
            if m:
                regs = self._encode_real(float(value))
                self._call("write_registers",
                           self._hr_of_md(int(m.group(1))), regs)
                return WriteResult(True, None)
            m = _MX.match(address)
            if m:
                hr, bit = self._hr_bit_of_mx(int(m.group(1)), int(m.group(2)))
                with self._lock:
                    cur = self._read_regs(hr, 1)[0]
                    new = (cur | (1 << bit)) if bool(value) else (cur & ~(1 << bit))
                    self._call("write_register", hr, new & 0xFFFF)
                return WriteResult(True, None)
            return WriteResult(False, ErrKind.BAD_ADDRESS, address)
        except _BadAddress as e:
            return WriteResult(False, ErrKind.REJECTED, str(e))
        except (ConnectionError, OSError, TimeoutError) as e:
            return WriteResult(False, ErrKind.CONN_LOST, str(e))
        except Exception as e:                       # noqa: BLE001
            return WriteResult(False, ErrKind.UNKNOWN, str(e))
