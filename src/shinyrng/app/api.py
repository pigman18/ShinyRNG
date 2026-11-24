"""面板后端（pywebview）：开窗口、把后端输出推给前端、把按钮翻译成命令行。

为什么不继续用 tkinter：
  ttk 的页签 / 边框 / 按钮由系统主题绘制，没有圆角概念，改参数改不出来。
  换成 WebView 后界面层就是 HTML/CSS，想怎么画就怎么画。

这一层只有三件事，别的都别塞进来：
    1. 配置读写（var/config.json）
    2. 拉起 / 停止子进程，把 stdout 逐行转发给前端
    3. 把「场景 + 游戏 + 动作 + 表单值」翻译成命令行（真正的翻译表在 titles/*/scenes.py）
"""
from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
import threading
import time
from collections import deque

from .. import paths
from ..titles import registry

# 导入即注册：面板/CLI 都靠这一句把两代的场景装进 registry。
registry.load_builtin()


# ------------------------------------------------------------------ 配置

DEFAULT_CFG = {
    # 首次没有 config.json 时的默认值。gen3 那份用 roms/FireRed 里的 ROM；
    # 换机器 / 换 ROM 时在面板顶部点「浏览」重新选一次即可。
    "rom": str(paths.rom_for("FireRed")),
    "fps": "300",
    "scale": "2",
    "showfps": "开",
}

LOG_MAX = 2 * 1024 * 1024       # 超过 2MB 就轮转成 run.log.1
PY = sys.executable


def _rotate_log() -> None:
    """开跑前轮转：run.log → run.log.1，只留一份旧的。"""
    log = paths.run_log()
    try:
        if log.is_file() and log.stat().st_size > LOG_MAX:
            old = log.with_name("run.log.1")
            if old.is_file():
                old.unlink()
            log.rename(old)
    except OSError:
        pass


def _log_write(text: str) -> None:
    """写日志文件。失败就算了，绝不影响界面。"""
    try:
        with open(paths.run_log(), "a", encoding="utf-8") as f:
            f.write(text)
    except OSError:
        pass


def _load_cfg() -> dict:
    try:
        cfg = json.loads(paths.config_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    out = dict(DEFAULT_CFG)
    out.update({k: v for k, v in cfg.items() if v not in (None, "")})
    return out


def _save_cfg(cfg: dict) -> None:
    try:
        paths.config_file().write_text(
            json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


# ------------------------------------------------------------------ 命令行翻译

def build_args(page: str, action: str, params: dict, game: str = "") -> list:
    """把「场景 + 当前游戏 + 动作 + 表单值」翻译成命令行。

    翻译表本身在各世代的 scenes.py 里（titles.registry 统一登记），
    这里只留一个薄壳：全局动作（读档/同步/试玩/读宝可梦）不属于任何场景。
    """
    game = game or registry.default_game()
    if not page:                                  # 全局动作
        act = registry.actions(game).get(action)
        if act is None:
            raise ValueError("「%s」这个动作不支持当前游戏（%s）"
                             % (action, registry.game_name(game)))
        if not act.get("ready", True):
            raise ValueError(act.get("note") or "这个动作还没接入")
        return list(act["argv"])
    return registry.build_args(page, action, params or {}, game)


def script_for(page: str, game: str = "") -> str:
    """这个场景在这款游戏下用哪个入口模块（`python -m <mod>`）。"""
    game = game or registry.default_game()
    if not page:                                  # 全局动作
        return registry.default_script(game)
    try:
        return registry.script(page, game)
    except (KeyError, AttributeError):
        return registry.default_script(game)


# ------------------------------------------------------------------ API

class Api:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.lines: deque[str] = deque()
        self.lock = threading.Lock()
        self.status = "空闲"
        self.shot_cache: dict[str, str] = {}
        self.shot_mtime = 0.0
        self.shot_data = ""
        self.shot_name = ""

    # ── 配置 ──────────────────────────────────────────────
    def config(self) -> dict:
        return _load_cfg()

    def scenes(self) -> dict:
        """把所有世代和场景交给前端：页签、表单字段、哪些置灰都在这。"""
        return registry.snapshot()

    def save_config(self, cfg: dict) -> None:
        _save_cfg(cfg)

    def detect_rom(self, path: str) -> dict:
        """按游戏文件本身认出是哪一款；认得出就顺带说是「能跑」还是「没接」。"""
        from .. import detect
        info = detect.detect(path)
        if not info:
            return {"ok": False, "gen": "", "title": "", "code": "", "via": "",
                    "supported": False,
                    "note": "按文件头和文件名都认不出这是哪一款，请在右下角手动选"}
        info["ok"] = True
        info["supported"] = info["gen"] in registry.games()
        if info["gen"] and not info["supported"]:
            info["note"] = info["note"] or "这一作还没接入，页签会全部置灰"
        return info

    def browse_rom(self) -> dict:
        import webview
        from .. import detect
        win = webview.windows[0] if webview.windows else None
        picked = win.create_file_dialog(
            webview.OPEN_DIALOG, directory=str(paths.ROMS),
            file_types=("游戏文件 (*.gba;*.nds;*.3ds;*.cci;*.cxi;*.app;*.cia)",
                        "GBA ROM (*.gba)", "NDS ROM (*.nds)",
                        "3DS (*.3ds;*.cci;*.cxi;*.app;*.cia)",
                        "全部 (*.*)"))
        if not picked:
            return {"path": ""}
        path = picked[0] if isinstance(picked, (list, tuple)) else picked
        cfg = _load_cfg()
        cfg["rom"] = path
        # 按游戏各存一份：切回火红时不用再翻一次目录
        info = detect.detect(path)
        if info and info["gen"]:
            roms = dict(cfg.get("roms") or {})
            roms[info["gen"]] = path
            cfg["roms"] = roms
        _save_cfg(cfg)
        return {"path": path, "detect": self.detect_rom(path)}

    # ── 任务 ──────────────────────────────────────────────
    def start(self, page, action: str, params: dict, cfg: dict,
              game: str = "") -> dict:
        if self.proc is not None and self.proc.poll() is None:
            return {"ok": False, "err": "先等当前任务结束，或者点「停止」。"}

        game = game or registry.default_game()
        try:
            args = build_args(page, action, params or {}, game)
        except (ValueError, KeyError) as e:
            return {"ok": False, "err": str(e).strip("'\"")}
        mod = script_for(page, game)
        # --close：面板上「跑完关模拟器」勾了就加。
        # 两代都有这个开关（gen3 → 关 mGBA，gen6 → 关 azahar）。
        if params.get("close") and page:
            args = args + ["--close"]

        cfg = cfg or {}
        keep = _load_cfg()                       # roms 等面板不管的键要留着
        keep.update({"rom": cfg.get("rom", DEFAULT_CFG["rom"]),
                     "fps": cfg.get("fps", "300"),
                     "scale": cfg.get("scale", "2"),
                     "showfps": cfg.get("showfps", "开")})
        _save_cfg(keep)

        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUNBUFFERED"] = "1"
        env["RNG_UI"] = "1"
        env["RNG_FPS"] = str(cfg.get("fps") or "300")
        env["RNG_SCALE"] = str(cfg.get("scale") or "2")
        env["RNG_SHOWFPS"] = "1" if (cfg.get("showfps") == "开") else "0"
        # src 布局没装包时子进程找不到 shinyrng，PYTHONPATH 必须由这里注入
        env["PYTHONPATH"] = str(paths.SRC) + (
            os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        # 两代都自己拉模拟器（gen3 → mGBA，gen6 → azahar），所以都要游戏文件
        rom = (cfg.get("rom") or "").strip('"')
        if rom:
            env["RNG_ROM"] = rom

        with self.lock:
            self.lines.clear()
        _rotate_log()
        _log_write("\n" + "=" * 72 + "\n")
        _log_write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {mod} "
                   f"{' '.join(args)}\n")
        _log_write("=" * 72 + "\n")

        # 模拟器由子进程自己拉（emu/mgba 或 emu/azahar），面板只负责把输出流出来
        return self._spawn(args, mod, env)

    def _spawn(self, args: list, mod: str, env: dict) -> dict:
        """起子进程：`python -u -m <mod> <args>`。"""
        self.status = "运行中…"
        try:
            self.proc = subprocess.Popen(
                [PY, "-u", "-m", mod] + args, cwd=str(paths.PROJECT), env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1)
        except OSError as e:
            self.status = "启动失败"
            return {"ok": False, "err": f"{type(e).__name__}: {e}"}
        threading.Thread(target=self._pump, args=(self.proc,), daemon=True).start()
        return {"ok": True, "cmd": " ".join(args)}

    def _pump(self, proc: subprocess.Popen) -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            raw = line.rstrip("\n")
            with self.lock:
                self.lines.append(raw)
            _log_write(raw + "\n")
        proc.wait()
        tail = f"[结束，退出码 {proc.returncode}]"
        with self.lock:
            self.lines.append(tail)
        _log_write(tail + "\n")
        self.status = "空闲" if proc.returncode == 0 else f"结束（{proc.returncode}）"

    def stop(self) -> dict:
        proc = self.proc
        if proc is None or proc.poll() is not None:
            return {"ok": False, "err": "没有在跑的任务"}
        # 只收自己这条进程树：以前是 taskkill /F /IM mGBA.exe，
        # 会把手动玩的窗口、并行 worker 一起杀掉。
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True, timeout=6)
        except (OSError, subprocess.SubprocessError):
            try:
                proc.terminate()
            except OSError:
                pass
        _log_write(f"[{time.strftime('%H:%M:%S')}] 用户点了「停止」\n")
        self.status = "已停止"
        return {"ok": True}

    # ── 轮询 ──────────────────────────────────────────────
    def open_log(self) -> dict:
        """用默认程序打开 run.log。"""
        try:
            log = paths.run_log()
            if not log.is_file():
                return {"ok": False, "err": "还没有日志，先跑一次任务"}
            os.startfile(str(log))          # noqa: S606  仅 Windows
            return {"ok": True}
        except OSError as e:
            return {"ok": False, "err": str(e)}

    def poll(self) -> dict:
        with self.lock:
            lines = list(self.lines)
            self.lines.clear()
        running = self.proc is not None and self.proc.poll() is None
        self._grab_shot()
        return {"lines": lines, "running": running, "status": self.status,
                "shot": self.shot_data, "shot_name": self.shot_name}

    def _grab_shot(self) -> None:
        """最近一张截图 → base64（WebView 直接显示，不用处理 file:// 权限）。"""
        shots = paths.shots_dir()
        try:
            pngs = [p for p in shots.glob("*.png")
                    if not p.name.startswith(("ui", "auto_", "window", "_fp", "f", "title"))]
            if not pngs:
                return
            newest = max(pngs, key=lambda p: p.stat().st_mtime)
            m = newest.stat().st_mtime
        except OSError:
            return
        if m == self.shot_mtime:
            return
        self.shot_mtime = m
        try:
            data = base64.b64encode(newest.read_bytes()).decode("ascii")
        except OSError:
            return
        self.shot_data = "data:image/png;base64," + data
        self.shot_name = newest.name
