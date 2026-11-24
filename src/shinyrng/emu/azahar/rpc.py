r"""
azaharrpc.py - Azahar RPC client, protocol v2 (full command set).
Discovered from source: src/core/rpc/packet.h in Azahar.

Unlike the old scripting/citra.py (v1, read/write memory only), this exposes:
  SetInput (11)      -> inject 3DS buttons / touch / circle pad  ** KEY BUTTON PRESS **
  LoadState (10)     -> load a savestate slot
  SaveState (9)
  TakeScreenshot (5) -> screenshot the emulated screen
  ReadMemory (1) / WriteMemory (2) / ProcessList (3) / SetGetProcess (4)

Enable first: qt-config.ini [Debugging] must have
    enable_rpc_server\default=false
    enable_rpc_server=true
(game must be closed when editing, and the \default flag MUST be false)

Button bits (InputInfo.buttons, HID pad):
  A=1<<0  B=1<<1  Select=1<<2  Start=1<<3
  Right=1<<4 Left=1<<5 Up=1<<6 Down=1<<7
  R=1<<8 L=1<<9 X=1<<10 Y=1<<11
  ZL=1<<14 ZR=1<<15  (check hid.h for exact)

Usage:
  python azaharrpc.py proc
  python azaharrpc.py read <addr> <len>
  python azaharrpc.py input <buttons_hex> [seconds]   # hold buttons, then release
  python azaharrpc.py press A 0.1                     # named button press
  python azaharrpc.py loadstate <slot>
  python azaharrpc.py shot <out.png>

这个文件现在住在 rng/gen6/ 里，和 bridge.py 同目录，gen6 模块已经自包含
（不再依赖 pokemon/gen6 那个临时工作目录）。
"""
import sys
import socket
import struct
import time

PORT = 45987
# AzaharPlus 2126.2-A uses RPC protocol v2. Older 2124.3-A used v1 (crippled, no SetInput).
VERSION = 2

BTN = {
    "A": 1 << 0, "B": 1 << 1, "SELECT": 1 << 2, "START": 1 << 3,
    "RIGHT": 1 << 4, "LEFT": 1 << 5, "UP": 1 << 6, "DOWN": 1 << 7,
    "R": 1 << 8, "L": 1 << 9, "X": 1 << 10, "Y": 1 << 11,
    "ZL": 1 << 14, "ZR": 1 << 15,
}
# InputFlags
FLAG_TOUCH = 1 << 2
FLAG_CIRCLE = 1 << 3

PKT = {
    "ReadMemory": 1, "WriteMemory": 2, "ProcessList": 3, "SetGetProcess": 4,
    "TakeScreenshot": 5, "ReadScreenshot": 6, "GetPerfStats": 7,
    "SetFreeCam": 8, "SaveState": 9, "LoadState": 10, "SetInput": 11,
}


class RPC:
    def __init__(self, host="127.0.0.1", port=PORT, timeout=5):
        self.s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.s.settimeout(timeout)
        self.host = host
        self.port = port
        self.req = 0

    def call(self, ptype, data=b""):
        self.req += 1
        header = struct.pack("<IIII", VERSION, self.req, ptype, len(data))
        self.s.sendto(header + data, (self.host, self.port))
        raw, _ = self.s.recvfrom(64 * 1024)
        ver, rid, rtype, size = struct.unpack("<IIII", raw[:16])
        return raw[16:16 + size]

    # ---- memory ----
    def read_mem(self, addr, size):
        out = b""
        while len(out) < size:
            n = min(size - len(out), 0x1000)
            r = self.call(PKT["ReadMemory"], struct.pack("<II", addr + len(out), n))
            if len(r) < n:
                break
            out += r[:n]
        return out

    def write_mem(self, addr, data):
        return self.call(PKT["WriteMemory"], struct.pack("<II", addr, len(data)) + data)

    # ---- process ----
    def process_list(self):
        procs = {}
        idx = 0
        while True:
            r = self.call(PKT["ProcessList"], struct.pack("<II", idx, 0x7FFFFFFF))
            if len(r) < 4:
                break
            n = struct.unpack("<I", r[:4])[0]
            if n == 0:
                break
            idx += n
            for i in range(n):
                chunk = r[4 + i * 0x14:4 + (i + 1) * 0x14]
                pid, tid, name = struct.unpack("<IQ8s", chunk)
                procs[pid] = (tid, name.rstrip(b"\x00").decode("ascii", "replace"))
        return procs

    # ---- INPUT (the key feature) ----
    def set_input(self, buttons=0, flags=0, tx=0, ty=0, cx=0, cy=0):
        """Apply input every HID update until the next call. buttons bitmask."""
        payload = struct.pack("<IIHHhh", buttons, flags, tx, ty, cx, cy)
        return self.call(PKT["SetInput"], payload)

    def release(self):
        return self.set_input(0, 0, 0, 0, 0, 0)

    def press(self, buttons, seconds=0.1):
        if isinstance(buttons, str):
            parts = buttons.upper().split("+")
            mask = 0
            for p in parts:
                mask |= BTN.get(p, 0)
        else:
            mask = int(buttons, 0) if isinstance(buttons, str) else buttons
        self.set_input(mask)
        time.sleep(seconds)
        self.release()
        return mask

    # ---- savestate ----
    # NOTE: server's ValidatePacket requires packet_size >= 8 bytes (two u32 args).
    # Sending only 4 bytes makes the request silently rejected with an EMPTY reply,
    # which looks exactly like "command not implemented". Always send 8 bytes.
    def load_state(self, slot=1):
        r = self.call(PKT["LoadState"], struct.pack("<II", slot, 0))
        if len(r) < 4:
            raise RuntimeError(
                "LoadState rejected (empty reply) -> this build has no LoadState command "
                "(needs Azahar >= 2127.0).")
        accepted = struct.unpack("<I", r[:4])[0]
        return accepted

    def save_state(self, slot=1):
        r = self.call(PKT["SaveState"], struct.pack("<II", slot, 0))
        if len(r) < 4:
            raise RuntimeError("SaveState rejected (empty reply) -> build too old.")
        return struct.unpack("<I", r[:4])[0]

    # ---- screenshot ----
    def screenshot(self, scale=1, flags=0):
        """取一帧画面，返回 (png 字节, w, h)；失败返回 (None, 0, 0)。"""
        r = self.call(PKT["TakeScreenshot"], struct.pack("<II", scale, flags))
        if len(r) < 16:
            return None, 0, 0
        result, w, h, size = struct.unpack("<IIII", r[:16])
        if result != 0:
            return None, 0, 0
        data = b""
        off = 0
        while len(data) < size:
            chunk = self.call(PKT["ReadScreenshot"], struct.pack("<II", off, min(0x4000, size - len(data))))
            if not chunk:
                break
            data += chunk
            off += len(chunk)
        return data[:size], w, h

    def shot(self, path, scale=1, flags=0):
        data, w, h = self.screenshot(scale, flags)
        if data is None:
            print("[!] screenshot failed")
            return False
        with open(path, "wb") as fh:
            fh.write(data)
        print(f"[+] saved {path} {w}x{h} ({len(data)} bytes)")
        return True


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return
    r = RPC()
    cmd = sys.argv[1].lower()
    if cmd == "proc":
        for pid, (tid, name) in r.process_list().items():
            print(f"pid={pid} title={tid:016X} name={name}")
    elif cmd == "read":
        a = int(sys.argv[2], 16)
        n = int(sys.argv[3], 0)
        d = r.read_mem(a, n)
        print(d.hex(" ") if d else "[!] read failed")
    elif cmd == "press":
        sec = float(sys.argv[3]) if len(sys.argv) > 3 else 0.1
        mask = r.press(sys.argv[2], sec)
        print(f"[+] pressed {sys.argv[2]} mask=0x{mask:X} for {sec}s")
    elif cmd == "hold":
        mask = sum(BTN.get(p, 0) for p in sys.argv[2].upper().split("+"))
        r.set_input(mask)
        print(f"[+] holding 0x{mask:X} (call release to stop)")
    elif cmd == "release":
        r.release()
        print("[+] released all")
    elif cmd == "loadstate":
        r.load_state(int(sys.argv[2]) if len(sys.argv) > 2 else 1)
        print("[+] load state requested")
    elif cmd == "shot":
        r.shot(sys.argv[2] if len(sys.argv) > 2 else "rpcshot.png")
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
