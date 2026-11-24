-- server.lua — mGBA(dev, --script) 控制服务，rng.py 驱动
-- 写法照抄 C:\code\Rom-Translator\bot\play_server_v2.lua 的成熟做法：
--   * 按键：emu:setKeys(mask) 直接设掩码，帧回调倒计时，到点 emu:setKeys(0) 清零
--   * 观察：screenshotToImage()+getPixel 在内存里算，不落盘（shot 才写 PNG）
--   * 按键后等画面"判稳"再返回

local PORT = tonumber(os.getenv("RNG_PORT") or "23450")
local OUT = os.getenv("RNG_OUT") or "."      -- 输出：截图 / 日志
local LOAD = os.getenv("RNG_LOAD") or OUT     -- 读存档的基准目录（游戏目录原件在这）
-- ★ 中文文件名绝不能走 os.getenv：Lua 在 Windows 上取到的是 ANSI 字节，会乱码。
--   一律由 Python 通过 socket 传 UTF-8 名字（见 load / savestate 的 arg）。
local UNICODE_PATH = os.getenv("RNG_UNICODE_PATH") == "1"

-- 把 "<名字>" 解析成真实路径。
-- ★ Lua 的 io.open 走 ANSI CRT，打不开中文路径；但 mGBA 自己是 UTF-8/宽字符，
--   命令行 -t 传中文原文件名是能正常加载的。所以 UNICODE_PATH 模式下由
--   Python 端负责确认文件存在（Python 处理 Unicode 没问题），这里不再拦。
-- ★ 非 UNICODE_PATH 模式保留存在性检查：emu:loadStateFile() 对不存在的文件
--   不报错（pcall 也是 true），不检查的话表现就是「什么都不发生」，极难排查。
local function resolve_state(name)
  local p = name
  if not name:match("[/\\]") then p = LOAD .. "/" .. name end
  local f = io.open(p, "rb")
  if f then f:close(); return p, p end
  if UNICODE_PATH then return p, p end
  return nil, p
end

local LOGP = os.getenv("RNG_LOG") or (OUT .. "/server.log")
local logf = io.open(LOGP, "w")
local function log(s) if logf then logf:write(s .. "\n") logf:flush() end end

local SEED, INIT, SB2 = 0x03005040, 0x02020000, 0x0300504C
local A = 1
local SETTLE_NEED, SETTLE_TIMEOUT = 6, 900

local S = {
  vframe = 0, keys = 0,
  target = nil, hold = 4, pressed = 0, press_frame = nil, mask = 1,
  left = 0, post = 0, kind = nil,   -- 简单状态机: "keys" -> "post" -> "settle"
  prev_fp = nil, stable = 0, spent = 0, changed = false, prev_d = nil, missed = 0,
  trace_left = 0, trace_rows = {}, suspend = false,
}

local function read_seed() return emu:read32(SEED) end

-- 32 位 LCRNG 距离（跳跃表，O(32)）：用来判断某一帧是否"跳过"了目标种子
local M, AD, MOD = 1103515245, 24691, 4294967296
local JT = { { M, AD } }
for i = 2, 32 do
  local m, a = JT[i-1][1], JT[i-1][2]
  JT[i] = { (m * m) % MOD, (m * a + a) % MOD }
end
local function mulmod(x, y)
  local xl, xh = x % 65536, math.floor(x / 65536)
  local yl, yh = y % 65536, math.floor(y / 65536)
  return ((xl * yl) + ((xl * yh + xh * yl) % 65536) * 65536) % MOD
end
local function step_seed(v, n)
  local i = 1
  while n > 0 do
    if n % 2 == 1 then v = (mulmod(v, JT[i][1]) + JT[i][2]) % MOD end
    n = math.floor(n / 2); i = i + 1
  end
  return v
end
local function dist(a, b)
  local d = 0
  for i = 1, 32 do
    local bit = 2 ^ (i - 1)
    if math.floor(a / bit) % 2 ~= math.floor(b / bit) % 2 then
      a = (mulmod(a, JT[i][1]) + JT[i][2]) % MOD
      d = d + bit
    end
  end
  return d
end

local function info()
  local seed = read_seed()
  local initial = emu:read16(INIT)
  local sb2 = emu:read32(SB2)
  local tid, sid = -1, -1
  if sb2 >= 0x02000000 and sb2 < 0x02040000 then
    tid, sid = emu:read16(sb2 + 0x0A), emu:read16(sb2 + 0x0C)
  end
  return seed, initial, tid, sid
end

-- ── 画面观察（不落盘）──────────────────────────────────────────────────
local function grab()
  if not emu.screenshotToImage then return nil end
  local ok, img = pcall(function() return emu:screenshotToImage() end)
  if ok then return img end
  return nil
end

local function lum(px)
  local r = math.floor(px / 65536) % 256
  local g = math.floor(px / 256) % 256
  local b = px % 256
  return math.floor((r * 30 + g * 59 + b * 11) / 100)
end

local function fingerprint()
  local img = grab()
  if not img then return "x" end
  local h = 0
  for y = 0, 159, 4 do
    for x = 0, 239, 4 do
      h = (h * 31 + lum(img:getPixel(x, y) or 0)) % 2147483647
    end
  end
  return "p" .. h
end

-- 字符画：亮度 6 档，用来"看见"画面
local function peek_art(x0, y0, w, h, step)
  local img = grab()
  if not img then return "(no image)" end
  local chars = " .:-=+*#%@"
  local lines = {}
  for y = y0, y0 + h - 1, step do
    local row = {}
    for x = x0, x0 + w - 1, step do
      local v = lum(img:getPixel(x, y) or 0)
      local i = math.floor(v * (#chars - 1) / 255) + 1
      row[#row + 1] = chars:sub(i, i)
    end
    lines[#lines + 1] = table.concat(row)
  end
  return table.concat(lines, "\n")
end

-- ── 命令 ─────────────────────────────────────────────────────────────
local function reply(cli, text) pcall(function() cli:send(text .. "\n") end) end

local function handle(line, cli)
  local cmd, arg = line:match("^(%S+)%s*(.-)$")
  if not cmd then return end

  if cmd == "state" then
    local seed, initial, tid, sid = info()
    reply(cli, string.format(
      "OK seed=%08X initial=%04X tid=%d sid=%d vframe=%d keys=%d pressed=%d missed=%d press_frame=%s target=%s kind=%s",
      seed, initial, tid, sid, S.vframe, S.keys, S.pressed, S.missed,
      S.press_frame and tostring(S.press_frame) or "-",
      S.target and string.format("%08X", S.target) or "-", S.kind or "-"))

  elseif cmd == "arm" then
    local hex, hold = arg:match("^(%x+)%s*(%d*)$")
    if not hex then reply(cli, "ERR arm <hexseed> [hold]") return end
    S.target = tonumber(hex, 16)
    S.frame_target = nil
    S.hold = tonumber(hold) or 4
    S.mask = A
    S.pressed, S.press_frame, S.prev_d, S.missed = 0, nil, nil, 0
    reply(cli, string.format("OK armed=%08X hold=%d", S.target, S.hold))

  elseif cmd == "armframe" then
    -- 比种子更适合"对话后遇敌"：剧情消耗的步数不可预测，但帧是可控的
    local d, hold = arg:match("^(%d+)%s*(%d*)$")
    if not d then reply(cli, "ERR armframe <delta> [hold]") return end
    S.target = nil
    S.frame_target = S.vframe + tonumber(d)
    S.hold = tonumber(hold) or 4
    S.pressed, S.press_frame, S.prev_d, S.missed = 0, nil, nil, 0
    reply(cli, string.format("OK armed_frame=%d hold=%d now=%d",
      S.frame_target, S.hold, S.vframe))

  elseif cmd == "load" then
    local name = arg
    if name == "" then reply(cli, "ERR load <存档名>") return end
    local path, where = resolve_state(name)
    if not path then reply(cli, "ERR 找不到存档 " .. where) return end
    local ok, err = pcall(function() emu:loadStateFile(path) end)
    S.target, S.frame_target = nil, nil
    S.pressed, S.press_frame, S.missed = 0, nil, 0
    S.keys, S.left, S.kind, S.hold_until = 0, 0, nil, nil
    pcall(function() emu:setKeys(0) end)
    reply(cli, (ok and "OK loaded=" or "ERR ") .. path .. (ok and "" or (" " .. tostring(err))))

  elseif cmd == "loadarm" then
    -- 载入即时存档并在同一条命令里设好帧目标：避免 TCP 往返期间游戏多跑几十帧
    -- mask 可选：1=A 2=B 16=右 32=左 64=上 128=下，野外走路用方向键
    local name, d, hold, mask = arg:match("^(%S+)%s+(%-?%d+)%s*(%d*)%s*(%d*)$")
    if not name then reply(cli, "ERR loadarm <state> <delta> [hold] [mask]") return end
    local dnum = tonumber(d)
    if dnum < 0 then reply(cli, "ERR delta 不能为负（目标已过去，换下一个点）") return end
    local path, where = resolve_state(name)
    if not path then reply(cli, "ERR 找不到存档 " .. where) return end
    local ok, err = pcall(function() emu:loadStateFile(path) end)
    if not ok then reply(cli, "ERR load " .. tostring(err)) return end
    S.target = nil
    S.frame_target = S.vframe + dnum
    S.hold = tonumber(hold) or 4
    S.mask = tonumber(mask) or A
    S.pressed, S.press_frame, S.prev_d, S.missed = 0, nil, nil, 0
    S.keys, S.left, S.kind, S.hold_until = 0, 0, nil, nil
    pcall(function() emu:setKeys(0) end)
    reply(cli, string.format("OK loaded delta=%d frame_target=%d mask=%d",
      dnum, S.frame_target, S.mask))

  elseif cmd == "loadarmseed" then
    -- 载入存档后立刻读种子、按「advance 步数」设目标种子并等它命中再按键。
    -- 比按帧精确：这块地形每帧走 1~9 步不等，等 N 帧对不准 advance。
    local name, n, hold, mask = arg:match("^(%S+)%s+(%-?%d+)%s*(%d*)%s*(%d*)$")
    if not name then reply(cli, "ERR loadarmseed <state> <steps> [hold] [mask]") return end
    local steps = tonumber(n)
    if steps < 0 then reply(cli, "ERR steps 不能为负") return end
    local path, where = resolve_state(name)
    if not path then reply(cli, "ERR 找不到存档 " .. where) return end
    local ok, err = pcall(function() emu:loadStateFile(path) end)
    if not ok then reply(cli, "ERR load " .. tostring(err)) return end
    local seed0 = read_seed()
    S.target = step_seed(seed0, steps)
    S.frame_target = nil
    S.hold = tonumber(hold) or 4
    S.mask = tonumber(mask) or A
    S.pressed, S.press_frame, S.prev_d, S.missed = 0, nil, nil, 0
    S.keys, S.left, S.kind, S.hold_until = 0, 0, nil, nil
    pcall(function() emu:setKeys(0) end)
    reply(cli, string.format("OK seed0=%08X steps=%d target=%08X mask=%d",
      seed0, steps, S.target, S.mask))

  elseif cmd == "seek" then
    -- seek <state> <steps>：载入后精确走到 steps 步后的那个种子，但**不按键**。
    -- 用来建「前进基地」：先花一次时间跑到目标附近的 advance 并存即时存档，
    -- 之后每次从基地起步只要再等几百步，比每次从存档点跑一万多步快几十倍。
    local name, n = arg:match("^(%S+)%s+(%-?%d+)$")
    if not name then reply(cli, "ERR seek <state> <steps>") return end
    local steps = tonumber(n)
    if steps < 0 then reply(cli, "ERR steps 不能为负") return end
    local path, where = resolve_state(name)
    if not path then reply(cli, "ERR 找不到存档 " .. where) return end
    local ok = pcall(function() emu:loadStateFile(path) end)
    if not ok then reply(cli, "ERR load " .. tostring(name)) return end
    local seed0 = read_seed()
    S.target = step_seed(seed0, steps)
    S.frame_target = nil
    S.hold = 0
    S.mask = 0                              -- 0 = 到点只标记，不按键
    S.pressed, S.press_frame, S.prev_d, S.missed = 0, nil, nil, 0
    S.keys, S.left, S.kind, S.hold_until = 0, 0, nil, nil
    pcall(function() emu:setKeys(0) end)
    reply(cli, string.format("OK seed0=%08X steps=%d target=%08X", seed0, steps, S.target))

  elseif cmd == "hold" then
    local m, n = arg:match("^(%d+)%s+(%d+)$")
    if not m then reply(cli, "ERR hold <mask> <frames>") return end
    S.keys = tonumber(m)
    S.left = tonumber(n)
    S.kind = "keys"
    S.press_frame = S.vframe
    emu:setKeys(S.keys)
    reply(cli, string.format("OK hold=%d frames=%d", S.keys, S.left))

  elseif cmd == "trace" then
    local n = tonumber(arg) or 600
    S.trace_rows = {}
    S.trace_left = n
    reply(cli, string.format("OK tracing=%d vframe=%d", n, S.vframe))

  elseif cmd == "look" then
    local seed, initial = info()
    reply(cli, string.format("OK vframe=%d keys=%d fp=%s seed=%08X initial=%04X kind=%s",
      S.vframe, S.keys, fingerprint(), seed, initial, S.kind or "-"))

  elseif cmd == "peek" then
    local x, y, w, h, st = arg:match("^(%d+)%s+(%d+)%s+(%d+)%s+(%d+)%s*(%d*)$")
    reply(cli, "OK")
    pcall(function()
      cli:send(peek_art(tonumber(x), tonumber(y), tonumber(w), tonumber(h),
                        tonumber(st) or 4) .. "\n")
    end)

  elseif cmd == "species" then
    -- 敌方 BattleMon 的物种：gBattleMons 里敌方那只，
    -- 结构头在 0x02023B9C（PID 在 +0x48 = 0x02023BE4），species 在 +0x00
    local sp = emu:read16(0x02023B9C)
    local lvl = emu:read8(0x02023B9C + 0x14)
    reply(cli, string.format("OK species=%d level=%d", sp, lvl))

  elseif cmd == "scan16" then
    -- scan16 <hex16> <start> <end>：按 2 字节对齐搜 u16（找 species 这类字段）
    local hex, s1, s2 = arg:match("^(%x+)%s+(%x+)%s+(%x+)$")
    if not hex then reply(cli, "ERR scan16 <hex16> <start> <end>") return end
    local val = tonumber(hex, 16)
    local a, b = tonumber(s1, 16), tonumber(s2, 16)
    local out = {}
    for addr = a, b - 2, 2 do
      if emu:read16(addr) == val then
        out[#out + 1] = string.format("%08X", addr)
        if #out >= 40 then break end
      end
    end
    reply(cli, "OK " .. table.concat(out, " "))

  elseif cmd == "scan" then
    -- scan <hex32> <start> <end>：在内存里搜 4 字节值（按 4 字节对齐），返回命中地址
    local hex, s1, s2 = arg:match("^(%x+)%s+(%x+)%s+(%x+)$")
    if not hex then reply(cli, "ERR scan <hex32> <start> <end>") return end
    local val = tonumber(hex, 16)
    local a, b = tonumber(s1, 16), tonumber(s2, 16)
    local out = {}
    for addr = a, b - 4, 4 do
      if emu:read32(addr) == val then
        out[#out + 1] = string.format("%08X", addr)
        if #out >= 32 then break end
      end
    end
    reply(cli, "OK " .. table.concat(out, " "))

  elseif cmd == "read" then
    -- read <addr> <len>：按字节读内存，调试用
    local addr, n = arg:match("^(%x+)%s*(%d*)$")
    if not addr then reply(cli, "ERR read <hexaddr> [len]") return end
    local a = tonumber(addr, 16)
    local len = math.min(tonumber(n) or 16, 256)
    local parts = {}
    for i = 0, len - 1 do
      parts[#parts + 1] = string.format("%02X", emu:read8(a + i))
    end
    reply(cli, "OK " .. table.concat(parts, " "))

  elseif cmd == "pid" then
    local out = {}
    -- 0x020243D8：礼物宝可梦（游戏城兑换等）入队后的 PID，实测稳定
    for _, addr in ipairs({ 0x02023F8C, 0x0202402C, 0x020241E4, 0x02024284, 0x020243D8 }) do
      local v = emu:read32(addr)
      if v and v ~= 0 and v ~= 0xFFFFFFFF then
        out[#out + 1] = string.format("%08X:%08X", addr, v)
      end
    end
    reply(cli, "OK " .. table.concat(out, " "))

  elseif cmd == "shot" then
    local name = (arg ~= "" and arg) or "shot"
    local path = OUT .. "/" .. name .. ".png"
    pcall(function() emu:screenshot(path) end)
    local f = io.open(path, "rb")
    local ok = f ~= nil
    if f then f:close() end
    reply(cli, (ok and "OK " or "ERR ") .. path)

  elseif cmd == "save" then
    local name = (arg ~= "" and arg) or "fresh"
    local path = OUT .. "/" .. name .. ".ss1"
    -- flags 3 = SCREENSHOT|SAVEDATA，避免夹带 RTC/元数据导致跨次不一致
    pcall(function() emu:saveStateFile(path, 3) end)
    local f = io.open(path, "rb")
    local ok = f ~= nil
    if f then f:close() end
    reply(cli, (ok and "OK " or "ERR ") .. path)

  elseif cmd == "savestate" then
    -- 就地更新唯一的即时存档（游戏目录里的原文件，文件名由 socket 传进来）。
    -- saveStateFile 是 O_TRUNC 就地写，不造任何副本 / 硬链接别名。
    -- 成功与否由 Python 端比对 mtime 判定，这里不再用 io.open 检查
    -- （中文路径下 Lua 的 ANSI CRT 打不开，会误报 ERR）。
    if arg == "" then reply(cli, "ERR savestate <存档名>") return end
    local path = LOAD .. "/" .. arg
    local ok = pcall(function() emu:saveStateFile(path, 3) end)
    reply(cli, (ok and "OK " or "ERR ") .. path)

  elseif cmd == "quit" then
    reply(cli, "OK bye")
  else
    reply(cli, "ERR unknown " .. cmd)
  end
end

-- ── 连接 ─────────────────────────────────────────────────────────────
local srv = socket.bind("127.0.0.1", PORT)
if not srv then log("bind failed " .. PORT) return end
srv:listen(4)

local clients = {}
local function attach(cli)
  clients[cli] = { buf = "" }
  cli:add("received", function()
    local chunk = cli:receive(8192)
    if not chunk then clients[cli] = nil pcall(function() cli:close() end) return end
    local st = clients[cli]
    if not st then return end
    st.buf = st.buf .. chunk
    while true do
      local nl = st.buf:find("\n", 1, true)
      if not nl then break end
      local one = st.buf:sub(1, nl - 1)
      st.buf = st.buf:sub(nl + 1)
      if one ~= "" then handle(one, cli) end
    end
  end)
  cli:add("error", function() clients[cli] = nil pcall(function() cli:close() end) end)
end

-- ── 每帧状态机 ───────────────────────────────────────────────────────
local function step()
  if S.suspend then return end        -- 手动跑帧期间不要重入
  S.vframe = S.vframe + 1

  -- 帧命中 -> 按键（对话/剧情类遭遇用这个，RNG 消耗不可预测但帧可控）
  -- mask 默认 A；野外走路会传方向键掩码
  if S.frame_target and S.pressed == 0 and S.vframe >= S.frame_target then
    S.pressed, S.press_frame = 1, S.vframe
    S.keys, S.left, S.kind = S.mask or A, S.hold, "keys"
    S.frame_target = nil
    emu:setKeys(S.keys)
    log(string.format("[press-frame] vframe=%d mask=%d", S.vframe, S.keys))
  end

  -- 种子命中 -> 开始按 A；若某一帧直接跳过目标，记 missed
  if S.target and S.pressed == 0 then
    local cur = read_seed()
    local d = dist(cur, S.target)
    if d == 0 then
      S.pressed, S.press_frame = 1, S.vframe
      S.keys, S.left, S.kind = S.mask or A, S.hold, "keys"
      emu:setKeys(S.keys)
      log(string.format("[press] vframe=%d seed=%08X", S.vframe, S.target))
    elseif S.prev_d and S.prev_d <= 4 and d > 4 then
      S.missed = 1
      S.target = nil
      log(string.format("[miss] 跳过目标 seed=%08X (上一帧还差 %d 步)", S.target or 0, S.prev_d))
    end
    S.prev_d = d
  end

  if S.kind == "keys" then
    S.left = S.left - 1
    if S.left <= 0 then
      emu:setKeys(0)                  -- 整体清零，别用 clearKey/clearKeys
      S.keys = 0
      S.kind = "settle"
      S.prev_fp, S.stable, S.spent, S.changed = nil, 0, 0, false
    end
    return
  end

  if S.kind == "settle" then
    local fp = fingerprint()
    S.spent = S.spent + 1
    if S.prev_fp and fp ~= S.prev_fp then S.changed = true end
    if S.prev_fp and fp == S.prev_fp then S.stable = S.stable + 1 else S.stable = 0 end
    S.prev_fp = fp
    if (S.changed or S.target == nil) and S.stable >= SETTLE_NEED then
      S.kind = nil
    elseif S.spent > SETTLE_TIMEOUT then
      S.kind = nil
    end
  end
end

callbacks:add("frame", function()
  step()
  if S.trace_left > 0 then
    S.trace_rows[#S.trace_rows + 1] = string.format("%d,%08X", S.vframe, read_seed())
    S.trace_left = S.trace_left - 1
    if S.trace_left == 0 then
      local f = io.open(OUT .. "/trace.csv", "w")
      if f then
        f:write("vframe,seed\n" .. table.concat(S.trace_rows, "\n") .. "\n")
        f:close()
      end
      log("[trace] done rows=" .. #S.trace_rows)
    end
  end
  for cli in pairs(clients) do pcall(function() cli:poll() end) end
  local ok, nc = pcall(function() return srv:accept() end)
  if ok and nc then attach(nc) end
end)

log("listening " .. PORT .. " out=" .. OUT)
