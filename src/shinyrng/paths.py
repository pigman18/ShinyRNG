"""paths.py — 全项目唯一的路径来源。

以前路径散落在 `gen3/cli.py` 的 `GAME / "mGBA"`、`gen6/launcher.py` 的
`E:\\GAME\\3DS\\...`、`webui.py` 的 `ui/config.json` 三个地方，换台机器就要
逐处改。现在只有这张表，任何模块都从这里取。

目录约定：

    PROJECT/
      ├─ emulators/mgba/      mGBA dev 构建（支持 --script）
      ├─ emulators/azahar/    Azahar（带 RPC 补丁）
      ├─ roms/<Game>/         按游戏分文件夹，ROM / .sav / .ss1 都放这里
      ├─ var/                 运行态（配置、日志、截图、锚点）→ .gitignore
      └─ src/shinyrng/        代码

环境变量仍然全部可用（面板就是这么把当前 ROM 传给子进程的），
只是默认值改成从这张表取，不再从「代码文件在哪」往上推。
"""
from __future__ import annotations

import os
from pathlib import Path

# src/shinyrng/paths.py → parents[2] 是项目根
PROJECT = Path(__file__).resolve().parents[2]
SRC = PROJECT / "src"
ROMS = PROJECT / "roms"
EMULATORS = PROJECT / "emulators"
VAR = PROJECT / "var"

# 面板与 CLI 都要读的静态资源（打进 wheel 的部分）
PKG = Path(__file__).resolve().parent
WEB = PKG / "web"
ASSETS = WEB / "assets"

MGBA_DIR = EMULATORS / "mgba"
AZAHAR_DIR = EMULATORS / "azahar"


# ------------------------------------------------------------------ 目录

def ensure_dirs() -> None:
    """首次运行时把 var 下的子目录建出来。幂等。"""
    for sub in ("", "shots", "wilds", "anchor", "calib"):
        (VAR / sub).mkdir(parents=True, exist_ok=True)


def var(*parts: str, mkdir: bool = True) -> Path:
    """var/ 下的一个路径；默认把父目录建出来。"""
    p = VAR.joinpath(*parts)
    if mkdir:
        p.parent.mkdir(parents=True, exist_ok=True)
    return p


# ------------------------------------------------------------------ 游戏文件

def game_dir(name: str) -> Path:
    """roms/<Game>/。不存在就建（空目录也能当 cwd 用）。"""
    p = ROMS / name
    p.mkdir(parents=True, exist_ok=True)
    return p


def _only(d: Path, *suffixes: str) -> Path | None:
    """目录里唯一的某种文件；一个都没有返回 None，多于一个返回最新的。

    多份并存是常态（.ss1 会被覆盖、.sav 有副本），所以按 mtime 取最新，
    而不是报错让用户自己去删。
    """
    if not d.is_dir():
        return None
    hits = [p for p in d.iterdir()
            if p.is_file() and p.suffix.lower() in suffixes]
    if not hits:
        return None
    return max(hits, key=lambda p: p.stat().st_mtime)


def rom_for(name: str) -> Path:
    """roms/<Game>/ 里那份 ROM。

    优先 `RNG_ROM` 环境变量（面板会传当前选中的文件），
    其次目录里唯一 / 最新的 .gba / .nds / .3ds / .cci。
    找不到返回一个「看起来应该在那」的路径，调用方自己判断 `.is_file()`。
    """
    env = os.environ.get("RNG_ROM")
    if env:
        return Path(env)
    d = game_dir(name)
    hit = _only(d, ".gba", ".nds", ".3ds", ".cci", ".cia")
    return hit if hit else d / f"{name}.gba"


def sav_for(name: str) -> Path:
    """游戏的电池存档（.sav / .dsv）。"""
    env = os.environ.get("RNG_SAV")
    if env:
        return Path(env)
    d = game_dir(name)
    hit = _only(d, ".sav", ".dsv", ".srm")
    return hit if hit else d / f"{name}.sav"


def state_for(name: str, slot: int = 1) -> Path:
    """即时存档 .ss1~.ss9。slot=1 是甜甜气息那份。"""
    env = os.environ.get("RNG_SS")
    if env:
        return Path(env)
    d = game_dir(name)
    hit = _only(d, f".ss{slot}")
    return hit if hit else d / f"{name}.ss{slot}"


# ------------------------------------------------------------------ 模拟器

def mgba_exe() -> Path:
    return Path(os.environ.get("RNG_MGBA") or MGBA_DIR / "mGBA.exe")


def mgba_portable_dir() -> Path:
    """mGBA 的「配置隔离副本」目录。

    mGBA 带 portable.ini 时把 config.ini / qt.ini 写在 exe 旁边，所以不能
    直接改 emulators/mgba 里的原配置（会把用户手动玩的那份也带跑）。
    刷闪前整目录拷一份到 emulators/mgba_run，改的是副本。
    """
    return Path(os.environ.get("RNG_EMU") or EMULATORS / "mgba_run")


def azahar_exe() -> Path:
    return Path(os.environ.get("RNG_AZAHAR") or AZAHAR_DIR / "azahar.exe")


def lua_script() -> Path:
    """mGBA 侧注入的 Lua 服务脚本。"""
    return PKG / "emu" / "mgba" / "server.lua"


# ------------------------------------------------------------------ 杂项

def config_file() -> Path:
    return var("config.json")


def run_log() -> Path:
    return var("run.log")


def shots_dir() -> Path:
    (VAR / "shots").mkdir(parents=True, exist_ok=True)
    return VAR / "shots"


def is_ascii_path(p: Path | str) -> bool:
    """mGBA 的存档走裸 fopen，路径含非 ASCII 就打不开。

    现在项目目录本身是纯英文，这条路只作为「用户把 ROM 放在中文目录」时的探测。
    """
    try:
        str(p).encode("ascii")
        return True
    except UnicodeEncodeError:
        return False
