"""mGBA 窗口几何：启动尺寸、整数缩放、帧数显示。

mGBA 的 `scaleMultiplier` / `width` / `height` 只在它自己 resize 时才写回配置，
**启动时并不按它们建窗口**（默认 1x）。所以两手都要：
  1. 启动前把这些值先写进 config.ini（`pin_window`），窗口一次到位；
  2. 启动后按边框差值反推，用 SetWindowPos 摆正（`fit_window`），
     再延后补几刀 —— ROM 加载完 mGBA 会自己把窗口顶回 1x。
"""
from __future__ import annotations

import re
import threading
from pathlib import Path

# 外框 - 视频区（实测：外框 = 240*倍数 + 16, 160*倍数 + 39）
WIN_DX, WIN_DY = 16, 39
# mGBA 的 width/height 是「视频区 - 菜单栏」，所以要减掉
WIN_MENU = 23

def fit_window(scale: int | None = None) -> None:
    """把 mGBA 窗口摆成整数倍大小。scale=None 读 RNG_SCALE。

    mGBA 的 scaleMultiplier / width / height 只在它自己 resize 时才写回，
    启动时并不按它们建窗口（默认 1x）。所以这里按当前窗口的边框差值反推，
    把视频区设成 240x160 * scale，保持整数缩放。
    """
    from .launch import SCALE as _SCALE
    scale = _SCALE if scale is None else scale
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return
    u = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        n = u.GetWindowTextLengthW(hwnd)
        if n:
            b = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(hwnd, b, n + 1)
            if b.value.startswith("mGBA - "):
                found.append(hwnd)
        return True

    u.EnumWindows(cb, 0)
    if not found:
        return
    for hwnd in found:                     # 有多个实例（并行 / 手动玩）时全部摆正
        _fit_one(u, hwnd, scale)


def _fit_one(u, hwnd, scale: int) -> None:
    import ctypes
    from ctypes import wintypes
    r = wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    cur_w, cur_h = r.right - r.left, r.bottom - r.top
    # 边框差值是固定值（实测），别再按「当前宽度能被 240 整除」去反推 ——
    # 一旦窗口不是整数倍就会算出错误的偏移，宽度再也纠正不回来。
    want_w, want_h = 240 * scale + WIN_DX, 160 * scale + WIN_DY
    if abs(cur_w - want_w) <= 2 and abs(cur_h - want_h) <= 2:
        return                             # 已经是目标尺寸，别重复 SetWindowPos（会闪）
    u.SetWindowPos(hwnd, 0, r.left, r.top, want_w, want_h, 0x0004)


def fit_window_later(scale: int | None = None, delays=(1.2, 2.4, 3.6, 5.0)) -> None:
    """ROM 加载完 mGBA 会自己 resize 一次（把窗口顶回 1x），所以要多补几刀。

    只补一次的话，用户会看到「先变成 2 倍，过一会儿又跳回 1 倍」。
    """
    for d in delays:
        threading.Timer(d, fit_window, args=(scale,)).start()


def pin_window(emu: Path, scale: int) -> None:
    """把窗口尺寸写进 config.ini，让 mGBA **启动时就按这个大小建窗口**。

    ★ 只靠启动后 SetWindowPos 会看到一个明显的「先 1x、再跳档」过程。
      mGBA 的 [ports.qt] width/height 是视频区（扣掉菜单栏）尺寸，提前写好就一次到位。
    """
    cfg = emu / "config.ini"
    if not cfg.is_file():
        return
    try:
        text = cfg.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return
    w, h = 240 * scale, 160 * scale - WIN_MENU
    new = text
    for key, val in (("width", w), ("height", h), ("scaleMultiplier", scale)):
        new = re.sub(rf"^{key}=.*$", f"{key}={val}", new, flags=re.M)
    if new != text:
        try:
            cfg.write_text(new, encoding="utf-8")
        except OSError:
            pass


def _show_fps() -> bool:
    from .launch import SHOW_FPS
    return SHOW_FPS


def pin_showfps(emu: Path) -> None:
    """把「窗口显示帧数」开关写进配置（mGBA 的 showFps）。"""
    cfg = emu / "config.ini"
    if not cfg.is_file():
        return
    try:
        text = cfg.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return
    new = re.sub(r"^showFps=.*$", f"showFps={1 if _show_fps() else 0}", text, flags=re.M)
    if new != text:
        try:
            cfg.write_text(new, encoding="utf-8")
        except OSError:
            pass


def pin_fps(emu: Path, fps: int) -> None:
    """把 mGBA 配置里的 fpsTarget 改回来。

    ★ mGBA 会把它读到的设置写回 config.ini，之后**命令行 -C 反而被配置盖住**。
      一次提速实验留下 fpsTarget=240，就会让 RNG 每秒走 1800 步
      （正常 90 步/秒），按键窗口窄到抓不住 —— 表现就是全部 miss、
      PID 一直是上一场的残留。启动前钳一下最保险。
    """
    cfg = emu / "config.ini"
    if not cfg.is_file():
        return
    try:
        text = cfg.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return
    if not re.search(r"^fpsTarget=", text, flags=re.M):
        return
    new = re.sub(r"^fpsTarget=.*$", f"fpsTarget={fps}", text, flags=re.M)
    if new != text:
        try:
            cfg.write_text(new, encoding="utf-8")
            print(f"  [emu] 配置里 fpsTarget 已被改回 {fps}（之前被写成了别的值）")
        except OSError:
            pass

