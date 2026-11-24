"""无头 Edge 截图自测（开发工具，不参与运行时）。

    python tools/shot.py 1306 913 名字 ["额外 JS"]

为什么要它：pywebview 那套在无桌面会话下起不来，用 msedge --headless 直接截
`src/shinyrng/web/index.html`。注入里手动 buildTabs / buildPages 并塞一份假
@@POKES，就能在没有模拟器的情况下看版式。

两个坑（都踩过）：
  · `--dump-dom` 的视口 = 窗口尺寸 − 边框(24×139)，`--screenshot` 不减，量测和
    截图要用不同尺寸，否则底部永远差 139px。
  · 不能带 `--virtual-time-budget`：页面里有 setInterval，永远不 idle，命令不返回。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "src" / "shinyrng" / "web"
SHOTS = ROOT / "var" / "shots"
SHOTS.mkdir(parents=True, exist_ok=True)
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

W, H = int(sys.argv[1]), int(sys.argv[2])
NAME = sys.argv[3] if len(sys.argv) > 3 else "shot"
EXTRA = sys.argv[4] if len(sys.argv) > 4 else ""

PAYLOAD = json.dumps({
    "tid": 38600, "sid": 2928,
    "party": [
        {"slot": 0, "species": 6, "name": "喷火龙", "level": 100, "hp": 297, "maxhp": 297,
         "pid": "1A2B3C4D", "nature": "爽朗", "ivs": [31, 31, 31, 31, 31, 31],
         "shiny": 1, "gender": 0, "egg_groups": [1, 14], "baby": 4, "baby_name": "小火龙",
         "item": "", "item_icon": "", "virus": "", "has_virus": False},
        {"slot": 1, "species": 149, "name": "快龙", "level": 55, "hp": 180, "maxhp": 200,
         "pid": "2B3C4D5E", "nature": "固执", "ivs": [20, 31, 25, 10, 22, 30],
         "shiny": 2, "gender": 1, "egg_groups": [14, 14], "baby": 147, "baby_name": "迷你龙",
         "item": "剩饭", "item_icon": "assets/itemicons/1.png", "virus": "", "has_virus": True},
    ],
    "pc": {"current": 0, "boxes": [{"index": 0, "mons": [
        {"slot": i, "species": s, "name": n, "level": 20 + i, "hp": 40, "maxhp": 60,
         "pid": "AABBCC%02X" % i, "nature": "坦率", "ivs": [10, 12, 14, 16, 18, 20],
         "shiny": 0, "gender": i % 3, "egg_groups": [5, 5], "baby": s, "baby_name": n,
         "item": "", "item_icon": "", "virus": "", "has_virus": False}
        for i, (s, n) in enumerate([(19, "小拉达"), (16, "波波"), (10, "绿毛虫"),
                                    (13, "独角虫"), (41, "超音蝠"), (21, "烈雀")])
    ]}]},
}, ensure_ascii=False)

INJECT = """
<script>
(function(){
  try{
    buildTabs(); buildPages();
    document.getElementById('tabPoints').classList.remove('on');
    document.getElementById('tabPokes').classList.add('on');
    document.getElementById('tblwrap').classList.add('off');
    document.getElementById('pokes').classList.add('on');
    subTab = 2;
    renderPokes(%PAYLOAD%);
    %EXTRA%
  }catch(e){ document.title = 'ERR ' + (e && e.message); }
})();
</script>
"""


def build(tmp: Path) -> None:
    html = (WEB / "index.html").read_text(encoding="utf-8")
    body = INJECT.replace("%PAYLOAD%", PAYLOAD).replace("%EXTRA%", EXTRA)
    tmp.write_text(html.replace("</body>", body + "</body>"), encoding="utf-8")


def run(args, pad=(24, 139)):
    prof = os.path.join(os.environ.get("TEMP", "C:/temp"), "_edgeprof_" + NAME)
    base = [EDGE, "--headless", "--disable-gpu", "--no-sandbox",
            "--no-default-browser-check", "--disable-extensions",
            "--user-data-dir=" + prof,
            "--window-size=%d,%d" % (W + pad[0], H + pad[1])]
    return subprocess.run(base + args, capture_output=True, text=True, timeout=90)


def main() -> int:
    tmp = WEB / ("_shot_%s.html" % NAME)
    build(tmp)
    shot = SHOTS / ("%s.png" % NAME)
    r = run(["--screenshot=" + str(shot), tmp.as_uri()], pad=(0, 0))
    tmp.unlink(missing_ok=True)
    if not shot.exists():
        print("SCREENSHOT FAIL", r.stderr[-400:])
        return 1
    try:
        from PIL import Image
        im = Image.open(shot)
        if im.size != (W, H):
            im.crop((0, 0, min(W, im.width), min(H, im.height))).save(shot)
    except Exception as e:  # noqa: BLE001
        print("crop fail", e)
    print("shot ->", shot)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
