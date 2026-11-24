"""下载 1-386 号宝可梦的火红叶绿（Gen3 真机）精灵图，存到 src/shinyrng/web/assets/spr/。

为什么单独下一套：
    pokes/ 里是 96x96 的官方立绘，缩到 40px 会被「拍扁」成一团糊；
    Gen3 真机图是 64x64 像素画，平色块 + 硬边，缩到 40px 依然棱角分明，
    而且和游戏里看到的完全一致。

来源：PokeAPI/sprites（GitHub 原始文件，可直连）
    spr/001.png    普通
    spr/001s.png   闪光（是真的异色图，不是同一张换个名字）

可重复运行：已存在的文件会跳过。用法：
    python fetch_sprites.py            # 全部 386
    python fetch_sprites.py 1 151      # 只下某个范围
"""
from __future__ import annotations

import concurrent.futures as cf
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "src" / "shinyrng" / "web" / "assets" / "spr"

BASE = ("https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/"
        "pokemon/versions/generation-iii/firered-leafgreen")
UA = {"User-Agent": "Mozilla/5.0 (rng-tool; personal use)"}

MAX_N = 386


def target(n: int, shiny: bool) -> Path:
    return OUT / ("%03d%s.png" % (n, "s" if shiny else ""))


def fetch(n: int, shiny: bool) -> tuple[int, str, bool]:
    """返回 (编号, 状态, 是否新下载)。"""
    dst = target(n, shiny)
    if dst.exists() and dst.stat().st_size > 100:
        return n, "skip", False
    url = "%s/%s%d.png" % (BASE, "shiny/" if shiny else "", n)
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers=UA)
            data = urllib.request.urlopen(req, timeout=25).read()
            if len(data) < 100:
                raise ValueError("empty")
            dst.write_bytes(data)
            return n, "ok", True
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return n, "404", False
        except Exception:
            pass
    return n, "fail", False


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    lo, hi = 1, MAX_N
    if len(sys.argv) >= 3:
        lo, hi = int(sys.argv[1]), int(sys.argv[2])

    jobs = [(n, sh) for n in range(lo, hi + 1) for sh in (False, True)]
    done = ok = fail = 0
    with cf.ThreadPoolExecutor(max_workers=12) as ex:
        for n, st, new in ex.map(lambda a: fetch(*a), jobs):
            done += 1
            if st == "ok":
                ok += 1
            elif st != "skip":
                fail += 1
            if done % 100 == 0:
                print("  %d/%d  (失败 %d)" % (done, len(jobs), fail), flush=True)
    print("完成：新下载 %d，失败 %d，目录 %s" % (ok, fail, OUT))
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
