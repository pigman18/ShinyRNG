"""下载 1-386 号宝可梦的图标和立绘（普通 + 闪光），存到 rng/pokes/。

来源：PokeAPI/sprites（GitHub 上的官方游戏素材解包，规则统一、可直连）。
宝可梦百科（wiki.52poke.com）有防盗链，直接请求返回 403，所以改用这个源。

    pokes/001.png      普通立绘（96x96）
    pokes/001s.png     闪光立绘
    pokes/icons/001.png  菜单小图标（32x32，第七世代风格）

可重复运行：已存在的文件会跳过。用法：
    python fetch_pokes.py            # 全部
    python fetch_pokes.py 1 151      # 只下某个范围
"""
from __future__ import annotations

import concurrent.futures as cf
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "src" / "shinyrng" / "web" / "assets" / "pokes"   # 放 ui 下，页面用相对路径直接引用
ICONS = OUT / "icons"

BASE = "https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon"
UA = {"User-Agent": "Mozilla/5.0 (rng-tool; personal use)"}

MAX_N = 386


def targets(n: int):
    return [
        (f"{BASE}/{n}.png", OUT / f"{n:03d}.png"),
        (f"{BASE}/shiny/{n}.png", OUT / f"{n:03d}s.png"),
        (f"{BASE}/versions/generation-vii/icons/{n}.png", ICONS / f"{n:03d}.png"),
    ]


def fetch(url: str, dst: Path, retries: int = 3) -> tuple[bool, str]:
    if dst.is_file() and dst.stat().st_size > 0:
        return True, "skip"
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=25) as r:
                data = r.read()
            if not data:
                raise ValueError("空文件")
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
            return True, f"{len(data)}B"
        except (urllib.error.URLError, OSError, ValueError) as e:
            if attempt == retries - 1:
                return False, str(e)[:60]
            time.sleep(1.5 * (attempt + 1))
    return False, "未完成"


def main() -> int:
    lo, hi = 1, MAX_N
    if len(sys.argv) >= 3:
        lo, hi = int(sys.argv[1]), int(sys.argv[2])

    OUT.mkdir(parents=True, exist_ok=True)
    ICONS.mkdir(parents=True, exist_ok=True)

    jobs = []
    for n in range(lo, hi + 1):
        jobs += targets(n)

    print(f"共 {len(jobs)} 个文件（{hi - lo + 1} 只 × 3），开始下载…")
    ok = skip = fail = 0
    fails = []
    t0 = time.time()

    with cf.ThreadPoolExecutor(max_workers=8) as pool:
        futs = {pool.submit(fetch, u, d): (u, d) for u, d in jobs}
        for i, fut in enumerate(cf.as_completed(futs), 1):
            good, info = fut.result()
            if good:
                if info == "skip":
                    skip += 1
                else:
                    ok += 1
            else:
                fail += 1
                fails.append((futs[fut][1].name, info))
            if i % 100 == 0 or i == len(jobs):
                el = time.time() - t0
                print(f"  {i}/{len(jobs)}  新下 {ok}  跳过 {skip}  失败 {fail}  "
                      f"{el:.0f}s", flush=True)

    print(f"\n完成：新下 {ok}，已有 {skip}，失败 {fail}，用时 {time.time() - t0:.0f}s")
    if fails:
        print("失败列表（前 10）：")
        for name, why in fails[:10]:
            print(f"  {name}: {why}")
        return 1
    print(f"目录：{OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
