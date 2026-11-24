# 面板协议

后端往 stdout 写这几种前缀的行，别的一律当普通日志。**只有 `RNG_UI=1` 时才发**
（面板拉子进程会设这个环境变量），命令行手跑不污染终端。

```
@@P      <pct>|<note>          进度，pct 0-100，note 可省
@@POINT  {row}                 新增一个闪光点（边扫边进表）
@@POINTS [{row}, ...]          整表（面板以这份为准，保留本地 got 标记）
@@GOT    {adv, got?, trying?}  正在打 / 已经抓到（可带整行 row）
@@POKES  {json}                队伍与 PC（「宝可梦」页签）
@@ZONE   {json}                当前地图遇敌表（第 1 步那排槽）
```

## 一行 = 一只候选

字段名固定，用不到的给 `null`。前端按列名取，不按位置。

| 字段 | 类型 | 说明 |
|---|---|---|
| `adv` | int | RNG 步 / 帧号。**跨命令稳定** |
| `pid` | str | 8 位大写十六进制 |
| `ivs` | [6]int | HP / 攻 / 防 / **特攻** / 特防 / 速 |
| `nature` | str | 性格名，直接可显示 |
| `gender` | int\|null | 0 ♂ / 1 ♀ / 2 无性别 |
| `shiny` | int | 0 普通 / 1 星闪 / 2 方块闪 |
| `owned` | bool\|null | 图鉴或队伍里是否已有 |
| `slot` | int\|null | 野生槽位（定点 / 礼物给 null） |
| `level` | int\|null | |
| `species` | int\|null | 图鉴编号 |
| `species_name` | str | 显示名 |

示例：

```json
{"adv": 16435, "pid": "407D3C83", "ivs": [31,0,25,10,26,18], "nature": "内敛",
 "gender": 0, "shiny": 1, "owned": null, "slot": 42, "level": 4,
 "species": 19, "species_name": "小拉达"}
```

## 三处必须一致的口径

1. **`ivs` 顺序**是 HP / 攻 / 防 / 特攻 / 特防 / 速。不是内存里的
   HP / 攻 / 防 / 速 / 特攻 / 特防 —— 反了会让「特攻 31」显示成「速度 31」。
2. **`gender`** 全世代统一 0 ♂ / 1 ♀ / 2 无性别。
   ⚠ gen6 内部是 1 = ♂ / 2 = ♀，必须在 `titles/xy/cli.py` 的 `_row_of` 里换过来。
3. **`adv`** 在一代内部必须稳定：`list` 打出来的数字原样喂给 `hunt`，还是同一只。

## 前端怎么用

`index.html` 每 120ms 调一次 `pywebview.api.poll()`，拿回新增的行，按前缀分派；
非 `@@` 前缀的行进日志缓冲。`@@GOT` 命中时把对应 `adv` 那行标成「已获取」。

pywebview 的 8 个方法名是前端硬编码的，改任何一个都要同步改 `index.html`：

```
detect_rom  browse_rom  start  stop  open_log  poll  config  scenes
```
