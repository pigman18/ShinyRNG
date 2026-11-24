"""模拟器适配层的公共约定。

每个模拟器后端要实现同一组能力，`titles/` 只依赖这组能力，不依赖具体模拟器：

    读内存        read(addr, n) -> bytes
    写内存        write(addr, data)            （目前只有 azahar 支持，用不到）
    按键          press(mask, seconds) / hold(mask, frames) / release()
    存 / 读档     save_state(slot) / load_state(slot)
    帧率          rate() -> 每秒推进多少步
    截图          shot(path) -> Path

差异点（各家自己处理，不要暴露给上层）：
    · mGBA 走 Lua TCP，按键单位是**帧**；
    · Azahar 走 UDP RPC，按键单位是**秒**。
    所以 `hold` 的语义交给各后端，`engine/execute.py` 只按「整帧数」算目标。
"""
from __future__ import annotations

from typing import Protocol


class Emulator(Protocol):
    """只要鸭子类型对得上就行，不强制继承。"""

    name: str

    def alive(self) -> bool: ...
    def read(self, addr: int, n: int) -> bytes: ...
    def press(self, mask: int, seconds: float = 0.05) -> None: ...
    def release(self) -> None: ...
    def save_state(self, slot: int = 1) -> bool: ...
    def load_state(self, slot: int = 1) -> bool: ...
    def rate(self) -> float: ...
    def shot(self, path) -> object: ...
