"""mGBA 侧 TCP 客户端 —— 和 `server.lua` 一对一。

`server.lua` 在 mGBA 内部起一个 `127.0.0.1:RNG_PORT` 的服务，接受纯文本行命令、
回 `OK ...` / `ERR ...`。这层只做「把命令打出去、把回行读回来」，不做语义判断。

为什么不用 mGBA 的 Python 绑定：用户在面板里手动开的窗口也要能读内存，
而绑定只能作用于自己进程内起的实例。Lua + TCP 两边都能接。
"""
from __future__ import annotations

import os
import socket
import time
from pathlib import Path

PORT = int(os.environ.get("RNG_PORT", "23450"))

class Client:
    def __init__(self, port: int = PORT, timeout: float = 30.0):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                self.sock = socket.create_connection(("127.0.0.1", port), timeout=5)
                self.sock.settimeout(60)
                self.buf = b""
                return
            except OSError as exc:
                last = exc
                time.sleep(0.2)
        raise SystemExit(f"[x] 连不上 Lua 服务 {port}: {last}")

    def cmd(self, line: str) -> str:
        self.sock.sendall((line + "\n").encode())
        while b"\n" not in self.buf:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise SystemExit("[x] 服务端断开")
            self.buf += chunk
        raw, self.buf = self.buf.split(b"\n", 1)
        return raw.decode("utf-8", "replace")

    def state(self) -> dict:
        line = self.cmd("state")
        out = {}
        for part in line[3:].split():
            key, _, val = part.partition("=")
            out[key] = val
        return out

    def shot(self, name: str) -> Path:
        line = self.cmd(f"shot {name}")
        if not line.startswith("OK "):
            raise SystemExit(f"[x] 截图失败: {line}")
        return Path(line[3:].strip())

    def arm(self, seed: int, hold: int) -> str:
        return self.cmd(f"arm {seed:08X} {hold}")

    def hold(self, mask: int, frames: int) -> str:
        return self.cmd(f"hold {mask} {frames}")

    def pid(self) -> dict:
        out = {}
        for item in self.cmd("pid")[3:].split():
            addr, _, val = item.partition(":")
            out[int(addr, 16)] = int(val, 16)
        return out

    def look(self) -> str:
        return self.cmd("look")

    def peek(self, x=0, y=0, w=240, h=160, step=8) -> str:
        """字符画：把画面按亮度画成 ASCII，用来「看见」屏幕。"""
        nl = bytes([10])
        self.sock.sendall(f"peek {x} {y} {w} {h} {step}".encode() + nl)
        lines = []
        need_head = True
        rows = (h + step - 1) // step
        while len(lines) < rows:
            while nl not in self.buf:
                chunk = self.sock.recv(65536)
                if not chunk:
                    return "\n".join(lines)
                self.buf += chunk
            raw, self.buf = self.buf.split(nl, 1)
            text = raw.decode("utf-8", "replace")
            if need_head:
                need_head = False
                if not text.startswith("OK"):
                    return text
                continue
            lines.append(text)
        return "\n".join(lines)

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


# ---------------------------------------------------------------- 两个功能
