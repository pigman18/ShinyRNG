# 架构

一套面板、一套命令、一套行格式，多世代共用。加一代新游戏 = 实现三个命令 + 一个注册文件，
面板自动多出一组可点 / 置灰的页签。

```
          ┌─────────────────────────────────────────┐
          │  app/            pywebview 面板          │
          │  web/            index.html + 资源       │
          └───────────────┬─────────────────────────┘
                          │ 子进程 + @@ 协议行
          ┌───────────────▼─────────────────────────┐
          │  titles/<game>/  这一作的知识 + 闭环      │
          │  titles/registry 场景 × 游戏 登记表       │
          └───────┬──────────────────────┬──────────┘
                  │                      │
       ┌──────────▼─────────┐  ┌─────────▼──────────┐
       │  engine/  闭环      │  │  emu/  模拟器适配   │
       │  算 / 落 / 核对      │  │  mgba / azahar     │
       └──────────┬─────────┘  └─────────┬──────────┘
                  │                      │
          ┌───────▼──────────────────────▼─────────┐
          │  core/  纯算术（零 I/O，可拿向量自检）    │
          └────────────────────────────────────────┘
```

**分层规则**（破了就会像旧代码那样堆成一坨）：

- `core/` 不含 I/O、不 import 任何别的层。
- `emu/` 只做「读内存、发按键、存读档、帧率、截图」，不知道什么是火红或 XY。
- `titles/` 只放这一作的内存布局、结构体、种族表、遇敌表、场景取数曲线。
- `engine/` 收「真的重复」的那几件：扫描骨架、锚点定位、偏移重算、进度输出、协议发出。
  **不强行合并两套定帧机制** —— 见下面「engine 收了什么、没收什么」。
- `app/` 只管窗口与子进程，不知道任何算法。

---

## 命令契约

每个世代必须提供三个命令，名字和语义固定：

| 命令 | 作用 | 必须做到 |
|---|---|---|
| `state` | 报当前状态 | 打印帧号、TID/SID、RNG 推进速度（帧/秒），一眼看出能不能等帧 |
| `list <场景> --frames N` | 从当前往后扫 N 帧，列闪光点 | 按协议发 `@@POINTS`；同时把「锚点」存下来 |
| `hunt <场景> <adv>` | 走到第 adv 帧、按键、读内存判定 | 抓完发 `@@GOT`，打印实际落点和误差 |

两条硬性要求：

1. **`adv` 必须跨命令稳定。** `list` 打印的 adv 原样喂给 `hunt`，必须还是同一只。
   做不到这一点，整个工具就是废的（见 `docs/notes/adv-vs-frame.md`）。
2. **判定闪光只认内存里的宝可梦结构。** 不靠截图、不靠对话框文案。
   截图只能告诉你「按到了没有」。

公共参数（各代可加自己的，但这几个同名同义）：

```
--frames N     往后扫多少帧 / 步
--load SLOT    先载入即时存档槽
--settle SEC   载入后等画面稳定几秒
--adv N        目标帧
--hold S       按键按住多久（单位各代不同，见 docs/notes/hold.md）
```

---

## 一作内部怎么分

```
stream.py / wildgen.py   帧流 + Result + 闪光数学（这一作的取数曲线）
kinds.py                 场景表：每种场景取几个随机数、按什么顺序
search.py                反查：给一个 EC/PID，在窗口里找出它是第几帧
pokes.py                 宝可梦结构解析（PK3 / PK6）、内存扫描
anchor.py / calib.py     锚点与标定持久化（var/）
scenes.py                注册到 titles.registry
cli.py                   命令行与协议输出
```

`kinds.py` 是最值得单独抽的一层：加一个「定点传说」场景，往往只是多一个
「取几个随机数、按什么顺序」的函数，其他全复用。

---

## 注册：场景 × 游戏 是一张二维表

页签只有一套，顺序由 `titles.registry.CANON` 定死：

```
press ① 定点 → gift ② 礼物 → talk ③ 对话遇敌 → wild ④ 野生
→ fossil ⑤ 化石 → rock ⑥ 碎岩 → egg ⑦ 培育屋的蛋
```

**页签 = 场景**（法定七种），**当前游戏 = 右下角下拉**。两者交叉决定跑哪个入口模块：

|  | Gen3 火红 | Gen6 X/Y |
|---|---|---|
| ① 定点 | `shinyrng.titles.frlg` | 置灰 |
| ② 礼物 | `shinyrng.titles.frlg` | `shinyrng.titles.xy` |
| ③~⑦ | `shinyrng.titles.frlg` | 置灰 |

所以每个世代只写「我这版这些场景怎么跑」，页签文字和顺序不用管：

```python
from ..registry import register_game, register_action, add

register_game("gen6", "Gen6 X/Y", note="3DS · 礼物 / 定点 已接",
              default_script="shinyrng.titles.xy")

# 不属于七种场景的按钮（读存档 / 同步 / 试玩 / 读宝可梦）也按游戏登记：
# 登记了才能点；ready=False 时点不动，note 就是置灰的理由。
register_action("gen6", "pokes", ["pokes"], ready=False,
                note="X/Y 的「宝可梦」页签还没接入")

add("gift", "gen6",
    script="shinyrng.titles.xy",
    list_fields=(("frames", "搜索范围", "20000"), ("load", "存档槽", "1")),
    get_fields=(("settle", "读档后等几秒", "6"),),
    to_args=_gift_args)
```

### 当前游戏从哪来：解析游戏文件，不靠手选

顶部的「游戏文件」是唯一真相来源。`detect.py` 按文件内容认游戏：

| 文件 | 认什么 | 位置 |
|---|---|---|
| `.gba` | 标题 + 游戏代码（`BPRJ` 火红 / `BPGJ` 叶绿） | 0x0A0 起 12 字节标题，0x0AC 起 4 字节代码 |
| `.3ds` `.cci` | NCSD 头 → 第 0 分区 NCCH 头的 Program ID | 分区表 0x120 → NCCH 内 0x114 |
| `.cxi` `.app` | 直接读 NCCH 头的 Program ID | 0x114 |
| 兜底 | 文件名里的 16 位十六进制 / 关键词 | — |

TitleID 只认常见几作（X `0004000000055D00`、Y `0004000000055E00`）；认得出名字
但这代没接会标黄提示，页签全部置灰。认不出就退回手动选，别装作知道。

---

## 路径：只有一个来源

所有路径从 `shinyrng.paths` 取，代码里不允许出现绝对路径：

```python
PROJECT / emulators / mgba / azahar / roms / var
paths.rom_for("FireRed")        # roms/FireRed/*.gba（唯一或最新那份）
paths.sav_for("FireRed")        # 同名 .sav
paths.state_for("FireRed", 1)   # .ss1 —— 甜甜气息那份
paths.mgba_exe() / paths.azahar_exe()
paths.var("shots")              # 运行态，自动 mkdir
```

环境变量仍然全部可用（面板就是这么把当前 ROM 传给子进程）：`RNG_ROM` `RNG_SAV`
`RNG_SS` `RNG_EMU` `RNG_MGBA` `RNG_AZAHAR` `RNG_PORT` `RNG_FPS` `RNG_SCALE` `RNG_UI`。

---

## 踩坑清单

这些是花钱买来的，别「优化」掉：

| 坑 | 现象 | 正确做法 |
|---|---|---|
| `UI_MODE` 在 import 时求值 | 面板里后设环境变量无效，命令行反而发协议行 | 用 `protocol.ui_mode()` 每次读 |
| 锚点被重建 | 同一份存档列出完全不同的闪光点 | 只在「没有锚点」或「完全对不上」时重建；`hunt` 永不重建 |
| 用 `lead += err` 回补误差 | 在两个值之间来回震荡 | 用实测量重算 `wait_at = target - delta` |
| `hold` 太长 | 跨十帧，生成帧抖 ±4，怎么调都追不上 | gen6 压到 0.05 秒（两三帧） |
| 按进程名 taskkill | 把手动玩的窗口、并行 worker 一起杀 | 只杀自己的 pid（`/T /PID`） |
| mGBA 少了 `portable.ini` | 配置跑到 `%APPDATA%`，fps/窗口隔离失效 | 整目录拷贝 |
| azahar 只拷 exe | 报 Qt platform plugin 缺失 | 整目录（33 dll + `plugins/` + `qt.conf`） |
| `webview.start(http_server=False)` | WebView2 下 `file://` 加载子目录图片失败，精灵图全白 | 必须 `http_server=True` |

---

## engine 收了什么、没收什么

| 模块 | 收的内容 | 共用方式 |
|---|---|---|
| `session.py` | 进度条、`fmt_sec`、`wait_note` | 纯输出，直接调 |
| `report.py` | `@@` 行的发出 + 「已拥有」快照 | 策略共用，`read_mons` 回调注入 |
| `plan.py` | 分块扫描骨架 | 骨架共用，`each_chunk` 取数各代给 |
| `locate.py` | `locate_offset` + 锚点三态决策 | 算法共用 |
| `offset.py` | **偏移重算与邻值顺延** | 唯一真正共用的精度算法 |
| `presser.py` | 定帧按键的**接口** | 接口统一，实现各自保留 |

### 为什么 `presser.py` 只统一接口

| | mGBA | Azahar |
|---|---|---|
| 定帧机制 | Lua `loadarmseed`，模拟器内部数步数 | 粗等（整份 MT 比对）+ 细等（2 字节下标轮询） |
| 精度 | 帧级精确，误差恒 0 | 剩 ±1 帧抖动，靠邻值顺延兜 |
| 失效模式 | 端口占用 / 进程残留 | 轮询跟不上 |

两套机制连失效方式都不一样，合成一份等于把两条已验证的路径都推翻重写。
所以 `Presser` 只规定「怎么重来 / 怎么落到第 N 帧 / 怎么读回」，
`MgbPresser` 包 `_attempt`，`AzaharPresser` 包 `_wait_and_press`。

### 场景知识不进通用层

`Presser.arm_at(frame, offset=, warm=)` 的两个参数刻意留给调用方：

- **野生**：`offset=WILD_OFFSET(258)`（判定起点比按键点晚 258 步），
  收敛基准是「反推出来的判定起点 `judge`」，不是 PID 落点；
- **礼物 / 化石**：`offset=0`，基准就是生成 PID 的那个 advance。

踩过两次：把 `WILD_OFFSET` 写进适配层 → 每轮差 4 步；
用 PID 落点当基准 → 差 14 → 72 → 86，不收敛。

### 还没收的

三处 frlg 主循环（礼物 / 化石 / 野生）的「命中后要做什么」差别很大
（化石要截图、野生要读物种+记槽位、礼物要写入库信息），
强行收成一个骨架会把差异全变成回调参数。等第三作接入再看共性。

## 包名别撞

- `titles/xy/stream.py` 不叫 `core.py`：`shinyrng.core` 是算术包，同名会互相抢。
- `emu/azahar/bridge.py` 和 `titles/xy` 分层：帧追踪属于 engine，内存读写属于 emu。
- 不要用 `core` 当「框架」的名字（旧代码就是因为 `framework` 撞了 `gen6/core.py` 才改名）。
