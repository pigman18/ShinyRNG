"""下载 Gen3 FRLG 道具图标到 ui/itemicons/{游戏道具ID}.png。

图标源与 fetch_pokes.py 一样用 PokeAPI/sprites；游戏内部道具 ID 与 PokeAPI
的 item id 不是一套，映射写在 items.py 的 ITEM_ICONS 里（按英文名对齐生成）。

用法：python fetch_items.py        （已存在的图标会跳过）
"""
from __future__ import annotations

import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE / "src"))        # items.py 归在 titles/frlg/
from shinyrng.titles.frlg import items         # noqa: E402

OUT = HERE / "src" / "shinyrng" / "web" / "assets" / "itemicons"
BASE = "https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/items"


def one(pair: tuple[int, str]) -> tuple[int, bool, str]:
    gid, slug = pair
    dst = OUT / f"{gid}.png"
    if dst.is_file() and dst.stat().st_size > 0:
        return gid, True, "已存在"
    url = f"{BASE}/{slug}.png"
    try:
        with urllib.request.urlopen(url, timeout=20) as r:
            data = r.read()
        if len(data) < 50:
            return gid, False, "内容为空"
        dst.write_bytes(data)
        return gid, True, ""
    except (urllib.error.URLError, OSError, ValueError) as e:
        return gid, False, str(e)[:60]


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    pairs = sorted(items.ITEM_ICONS.items())
    ok = fail = 0
    with ThreadPoolExecutor(max_workers=16) as ex:
        futs = [ex.submit(one, p) for p in pairs]
        for f in as_completed(futs):
            _, good, why = f.result()
            if good:
                ok += 1
            else:
                fail += 1
    print(f"道具图标：成功 {ok}，失败 {fail}，目录 {OUT}")
    if fail:
        print("失败的没有图标时，界面会退化成文字槽；可重跑本脚本补齐。")


if __name__ == "__main__":
    main()
