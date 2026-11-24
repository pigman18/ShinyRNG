# 乱数抓闪 / ShinyRNG

**算出第几步出闪，自动落到那一步抓到。**

PokeFinder 能告诉你「第 14320 步会出闪」，然后就没有然后了 —— 剩下那 14320 步得你自己数。
这个工具接着往下做：把模拟器精确推进到那一步、在最准的时机按下 A、再把内存里的
宝可梦读回来核对 PID 和个体。

不写存档、不改 ROM、不用金手指。只读内存，只发按键。

```bash
python run.py
```

---

## 目录

```
src/shinyrng/
  core/      纯算术（LCG / MT19937 / TinyMT / 闪光判定 / Method 1）—— 可拿官方向量自检
  emu/       模拟器适配（mgba / azahar / skyemu）
  titles/    每一作自己的知识（frlg 火红叶绿、xy 剑X Y）+ 场景注册表
  engine/    闭环：算 → 落 → 读回核对（Stage 2 合并中）
  app/       pywebview 面板后端
  web/       面板前端（index.html + 精灵图 / 道具图标）
roms/        <游戏名>/ 里放 ROM、.sav、.ss1
emulators/   mGBA（带 --script 的 dev 构建）、Azahar（带 RPC 补丁）
var/         运行态：config.json、run.log、shots、锚点、标定 —— 不进 git
tools/       一次性脚本：下精灵图、下图标、无头截图
tests/       向量测试
docs/        范围、架构、协议、踩坑记录
```

## 装什么

- Python 3.11+
- `pip install pywebview pillow`（`pip install -e ".[dev]"` 连 pytest 一起）

`emulators/` 和 `roms/` 里的二进制不在源码里，首次 clone 需要自己放：

| 放哪 | 放什么 |
|---|---|
| `emulators/mgba/` | mGBA **dev 构建**（必须支持 `--script`；稳定版不支持）。**`portable.ini` 必须一起带上**，否则配置会写到 `%APPDATA%`，fps / 窗口隔离失效 |
| `emulators/azahar/` | 带 RPC 补丁的 Azahar，**整目录**（33 个 dll + `plugins/` + `qt.conf`），只拷 exe 会报 Qt platform plugin 缺失 |
| `roms/FireRed/` | 火红 ROM + `.sav` + `.ss1`（甜甜气息存档就是 slot 1） |
| `roms/Gen6-X/` | X 的 `.3ds`。**不进 git**（2GB，超过 GitHub 单文件 100MB 上限），本地放或用 symlink |

## 命令

```bash
# 面板
python run.py

# 火红 / 叶绿
python -m shinyrng.titles.frlg sav                          # 读原档：存档次数、游戏时间
python -m shinyrng.titles.frlg wild --plan --frames 20000   # 列闪光点（甜甜气息）
python -m shinyrng.titles.frlg wild 25058                   # 落到第 25058 步、按 A
python -m shinyrng.titles.frlg gift --plan --frames 30000   # 礼物 / 定点
python -m shinyrng.titles.frlg eggplan --frames 200000      # 培育屋的蛋

# X / Y
python -m shinyrng.titles.xy state                # 主 RNG 下标、TID/SID、推进速度
python -m shinyrng.titles.xy list gift --frames 5000
python -m shinyrng.titles.xy hunt gift 3644
python -m shinyrng.titles.xy list gift --frames 5000 --seed 1A2B3C4D --tid 43210 --sid 3031   # 离线
```

## 一个必须搞清楚的概念

**advance（步）不是画面帧。** 这块地图实测 **1.11 步/帧**，另外约 10% 的步永远不是帧落点
（游戏在某些帧一次走 3/5/7/9 步）。所以：

- 表格里的 `adv` 是**步**，是绝对量，跨会话稳定，可以直接喂给 `press` / `hunt`；
- 「距当前」那一列只是参考，每次重启都会变（读档到脚本连上之间跑了几十帧）；
- 落在「被跳过的步」上的目标，游戏永远停不到那一刻，脚本会检出并自动换下一个点。

详见 `docs/notes/adv-vs-frame.md`。

## 支持范围

只做到 **Gen 7**，而且不是每一代都同等深度：

| 世代 | 平台 | 执行端 | 闭环 |
|---|---|---|---|
| Gen 2 | GB / GBC | mGBA | 未实现 |
| **Gen 3** | GBA | **mGBA（Lua）** | **已实测**（火红：定点 / 礼物 / 对话 / 野生 / 化石 / 碎岩 / 蛋） |
| Gen 4–5 | NDS | SkyEmu（计划） | 未实现 |
| **Gen 6** | 3DS | **Azahar（RPC）** | **礼物已实测**；定点 / 野生未接入 |
| Gen 7 | 3DS | Azahar | 未实现 |

完整清单见 `docs/scope.md`。

## 许可

GPL-3.0-or-later。

这一行的算法参考了 [PokeFinder](https://github.com/Admiral-Fish/PokeFinder)、
[3DSRNGTool](https://github.com/wwwwwwzx/3DSRNGTool) 和
[PokéBot Gen3](https://github.com/40Cakes/pokebot-gen3) 的研究成果，
它们都是 GPL 系，所以本项目同样选择 GPL。算法出处记在 `docs/notes/` 里，
不 vendor 别人的源码。
