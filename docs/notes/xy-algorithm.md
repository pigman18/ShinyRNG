# Gen6 算法出处

不 vendor 别人的源码（GPL 传染），这里只记公式和「去哪查」。算法对不上时
按这些路径去读原始实现。

## 内存地址（X / Y）

来自 3DSRNGTool `Util/NTRSeedAPI.cs`：

| 名称 | 地址 | 内容 |
|---|---|---|
| `BPOffset` | `0x1254F8` | RNG 初始化函数（r0 = 状态区地址，r1 = seed） |
| `MTOffset` | `0x08C52848` | **主 RNG**：u16 下标 + 624 个 u32（2500 字节） |
| `TinyOffset` | `0x08C52808` | 旁路 TinyMT（生成 TID/SID 用），**不是**生成宝可梦那颗 |
| `IDOffset` | `0x08C79C3C` | 3DSRNGTool 写的是这里，实测读到的是另一段 → 实际用 `0x08C79C2C` |

ORAS 是 `0x08C59E04` / `0x08C81340` / BP `0x125EC8`，跑红蓝宝石时改 `ADDR_*` 即可。

## 曾踩过的大坑

上一版把 `0x08C52808` 那颗 TinyMT 当成主 RNG，结果一路错到底：

- 它在对话 / 菜单 / 选择界面几乎不前进（0.6~1.3 步/秒）→「等帧」永远等不到；
- 用它往后推 2 万步反查真实 EC / PID，全空。

真正的 RNG 在 `0x8C52848`，约 60 步/秒在走。

## 生成顺序（对齐 `Gen6/Stationary6.cs` 的 `Generate()`）

```
[Advance(60)]   ← 不走「必定同步」时先空转 60 帧
EC              ← 加密常数
PID             ← 摇 1 次（有闪耀护符、非必同步、非锁闪时最多 3 次）
IV              ← 先保底 3 项 31，剩下随手摇
Ability
Nature
Gender
```

定点 / 礼物 / 野生在 Gen6 里**只有外围不同**（同步判定、保底个体、特性取法），
核心这段完全一样 —— 这就是 `titles/xy/generate.py` 只写一份的原因，
差异全交给 `kinds.py` 的参数。

## 闪光数学（Gen6 与 Gen3 口径不同）

```
xor = (PID >> 16) ^ (PID & 0xFFFF)
PSV = xor >> 4      TSV = (TID ^ SID) >> 4      PSV == TSV 即闪
PRV = xor & 0xF     TRV = (TID ^ SID) & 0xF     再相等则是方块闪
```

Gen3 没有 >>4 这一层，直接比 16 位：`TSV ^ PSV < 8` 就是星闪，等于 0 是方块闪。
两套都在 `core/shiny.py` 里，别混用。

## 参考项目（都读，都不抄）

- [PokeFinder](https://github.com/Admiral-Fish/PokeFinder) —— Gen3/4/5/8 的计算器
- [3DSRNGTool](https://github.com/wwwwwwzx/3DSRNGTool) —— Gen6/7 的计算器
- [PokéBot Gen3](https://github.com/40Cakes/pokebot-gen3) —— mGBA 侧的执行与内存读法
- [Project_Xs](https://github.com/niart120/Project_Xs) —— BDSP 的时间线思路
