-- rex-tree: an infinite tree of terminals, four children per node.
--
-- One Rex session ("Tree") holds every node. A node is one live terminal. The
-- session has a single window, the stage, which shows the current node, either
-- alone or beside its four children. Every other node is detached: running,
-- but not on screen. Navigating only moves blocks on and off the stage.
--
-- Paths are slot letters from the root: "/", "/e", "/e/d". The grid on screen
-- matches the keys:  E R
--                    D F

local SLOTS = { "e", "r", "d", "f" }
local SESSION = "Tree"
local TERM = "com.superlogical.terminal"
local SHELL = TERM .. ".shell"
local HOME = os.getenv("HOME")
local STATE_DIR = os.getenv("REX_TREE_STATE_DIR") or (HOME .. "/.local/state/rex-tree")
local STATE = STATE_DIR .. "/tree.json"

-- Settings come from a global table, set in init.lua before this is required:
--   rex_tree = { modifier = "ctrl+alt", cleanup = "mon 07:30, 18:00" }
local SETTINGS = rawget(_G, "rex_tree") or {}
local MODIFIERS = { alt = "⌥", ["ctrl+alt"] = "⌃⌥" }
local MOD = SETTINGS.modifier or "alt"
local KEY = MODIFIERS[MOD] or error('rex_tree.modifier must be "alt" or "ctrl+alt"', 0)
-- When to clean up the whole tree: times of day, each with an optional weekday.
local CLEANUP = SETTINGS.cleanup or nil
if CLEANUP then
  local days = { [""] = true, mon = true, tue = true, wed = true, thu = true, fri = true, sat = true, sun = true }
  for entry in (tostring(CLEANUP) .. ","):gmatch("%s*(.-)%s*,") do
    local day, hour, minute = entry:match("^(%a*)%s*(%d%d?):(%d%d)$")
    if not (day and days[day] and tonumber(hour) < 24 and tonumber(minute) < 60) then
      error('rex_tree.cleanup must be times such as "07:30" or "mon 07:30, fri 18:00"', 0)
    end
  end
end
local SOURCE = debug.getinfo(1, "S").source:gsub("^@", "")

-- Results of calls that must succeed.
local function must(result, err)
  if result == nil then error(err or "rex call failed", 0) end
  return result
end

-- The path of a program in bin, beside the real place of this file: the Rex
-- config folder usually has only a link to it.
local bin_dir
local function program(name)
  if not bin_dir then
    local r = must(rex.exec({ "/usr/bin/readlink", "-f", SOURCE }))
    bin_dir = r.stdout:gsub("%s+$", ""):match("^(.*)/[^/]+$") .. "/bin/"
  end
  return bin_dir .. name
end

-- State --------------------------------------------------------------------

local function load_state()
  local f = io.open(STATE, "r")
  if not f then return nil end
  local text = f:read("*a")
  f:close()
  local st = must(rex.json.decode(text))
  -- The group can be gone, if its last terminal was closed.
  while st.group ~= "/" and not st.nodes[st.group] do
    st.group = st.group and st.group:match("^(/.+)/[^/]+$") or "/"
  end
  return st
end

local function save_state(st)
  st.cleanup = CLEANUP -- for the label, which keeps the time
  local tmp = STATE .. ".tmp"
  local f, err = io.open(tmp, "w")
  if not f then
    must(rex.exec({ "/bin/mkdir", "-p", STATE_DIR }))
    f, err = io.open(tmp, "w")
  end
  if not f then error(err, 0) end
  f:write(must(rex.json.encode(st, { indent = true })))
  f:close()
  assert(os.rename(tmp, STATE))
end

-- Paths --------------------------------------------------------------------

local function child(path, slot)
  return path == "/" and "/" .. slot or path .. "/" .. slot
end

local function parent(path)
  if path == "/" then return nil end
  local up = path:match("^(.*)/[^/]+$")
  return up == "" and "/" or up
end

-- Whether a path is this node or anything below it.
local function within(path, top)
  return top == "/" or (path .. "/"):sub(1, #top + 1) == top .. "/"
end

local function check_path(path)
  if path ~= "/" and not (path .. "/"):match("^/[erdf]/") then
    error("bad path " .. path, 0)
  end
  for part in path:gmatch("[^/]+") do
    if not part:match("^[erdf]$") then error("bad path " .. path, 0) end
  end
  return path
end

-- Nodes -------------------------------------------------------------------

local function call(st, method, args)
  args = args or {}
  args.session_id = st.session_id
  return rex.call("session." .. method, args)
end

local function live_blocks(st)
  local live = {}
  for _, b in ipairs(must(call(st, "list_blocks")).blocks or {}) do
    live[b.block_id] = b
  end
  return live
end

-- A node exists if its terminal is alive or anything below it is.
local function exists(st, live, path)
  local n = st.nodes[path]
  if n and live[n.block] then return true end
  for _, s in ipairs(SLOTS) do
    if st.nodes[child(path, s)] and exists(st, live, child(path, s)) then return true end
  end
  return false
end

-- The map floats over the stage. It is not a node, and goes before navigating.
local function close_map(st)
  if st.map then rex.call("block.close", { session_id = st.session_id, block_id = st.map }) end
  st.map, st.map_at = nil, nil
end

-- Forget nodes that are gone, so that their slots are free again.
local function prune(st, live)
  local gone = {}
  for path in pairs(st.nodes) do
    if path ~= "/" and not exists(st, live, path) then gone[#gone + 1] = path end
  end
  for _, path in ipairs(gone) do st.nodes[path] = nil end
end

-- The working directory of the program in a node's terminal.
local function cwd_of(st, path)
  local n = path and st.nodes[path]
  if not n then return HOME end
  -- Not the terminal's pwd method: that needs a shell that reports it.
  local r = rex.call("block.method", {
    session_id = st.session_id, block_id = n.block, method = "process", args = {},
  })
  return r and r.foreground and r.foreground.cwd or HOME
end

local SHELLS = { zsh = true, bash = true, fish = true, sh = true, login = true }

-- What an unnamed node is called: its program's title, or its shell's folder.
local function auto_name(st, path)
  local n = st.nodes[path]
  local args = { session_id = st.session_id, block_id = n and n.block, method = "process", args = {} }
  local r = n and rex.call("block.method", args)
  local fg = r and r.foreground
  local text
  if not fg or SHELLS[fg.name] then
    -- A shell that is still starting has no process yet, but starts in its
    -- parent's folder.
    local cwd = fg and fg.cwd or cwd_of(st, parent(path))
    text = cwd == HOME and "~" or cwd:match("[^/]+$") or "/"
  else
    args.method = "title"
    local t = rex.call("block.method", args)
    text = t and t.title and t.title ~= "" and t.title or fg.name
  end
  local chars, count = {}, 0
  for ch in text:gmatch("[%z\1-\127\194-\244][\128-\191]*") do
    count = count + 1
    if count <= 24 then chars[count] = ch end
  end
  return table.concat(chars) .. (count > 24 and "…" or "")
end

local function name_of(st, path)
  local n = st.nodes[path]
  return n and n.name or path == "/" and "Command" or auto_name(st, path)
end

local function slot_of(path) return path:match("[^/]+$") end

-- Where a node is: "Command › Website › E api". Deep paths lose their middle.
local function breadcrumb(st, path)
  local paths = {}
  local p = path
  while p do
    table.insert(paths, 1, p)
    p = parent(p)
  end
  local parts = {}
  for i, at in ipairs(paths) do
    if i == 1 or i > #paths - 3 then
      local n = st.nodes[at]
      local named = at == "/" or n and n.name
      parts[#parts + 1] = (named and "" or slot_of(at):upper() .. " ") .. name_of(st, at)
    elseif i == 2 then
      parts[#parts + 1] = "…"
    end
  end
  return table.concat(parts, " › ")
end

-- Whether a terminal is at a shell.
local function at_shell(st, block)
  local r = rex.call("block.method", { session_id = st.session_id, block_id = block, method = "process", args = {} })
  return r and r.foreground and SHELLS[r.foreground.name] or false
end

-- Whether a terminal shows nothing but a shell's first prompt, with nothing typed.
local function blank(st, block)
  if not at_shell(st, block) then return false end
  local screen = rex.call("block.method", {
    session_id = st.session_id, block_id = block, method = "format", args = { trim = true } })
  if not (screen and type(screen.content) == "string") then return false end
  local text = screen.content:gsub("^Last login:[^\n]*\n", ""):gsub("%s+$", "")
  return not text:find("\n") and text:match("[$%%#]$") ~= nil and not text:match("[$%%#].*[$%%#]$")
end

-- An unused node: no name, color or description, and a blank terminal or none.
-- named: a name, color or description doesn't count as use.
local function unused(st, live, path, named)
  local n = st.nodes[path]
  if path == "/" or not named and (n.name or n.color or n.about) then return false end
  return not live[n.block] or blank(st, n.block)
end

-- What the program in a node says it is doing, such as "working".
local function state_of(st, path)
  local r = rex.call("block.method", { session_id = st.session_id, block_id = st.nodes[path].block,
    method = "program_status", args = {} })
  local record = r and (r.records or {})[1]
  return record and record.state
end

-- A parent is a node with children. Its own terminal is the S of its group.
local function is_parent(st, live, path)
  if path == "/" then return true end
  for _, s in ipairs(SLOTS) do
    if exists(st, live, child(path, s)) then return true end
  end
  return false
end

-- The node whose terminal is this block, or else the one on the stage.
local function here(st, block_id)
  for path, n in pairs(st.nodes) do
    if n.block == block_id then return path end
  end
  return st.current
end

local function count_children(st, live, path)
  local n = 0
  for _, s in ipairs(SLOTS) do
    if exists(st, live, child(path, s)) then n = n + 1 end
  end
  return n
end

-- Make sure a node has a live terminal. Returns its block ID.
local function ensure(st, live, path, cwd)
  local n = st.nodes[path]
  if n and live[n.block] then return n.block end
  local made = must(call(st, "new_block", {
    flavor = SHELL,
    label = breadcrumb(st, path),
    options = { cwd = cwd or cwd_of(st, parent(path)) },
  }))
  n = n or {}
  n.block = made.block_id
  st.nodes[path] = n
  live[n.block] = { block_id = n.block, placement = "detached" }
  return n.block
end

-- Labels and colours --------------------------------------------------------

-- "E docs   F api": the children of a node, except one.
local function list_children(st, live, path, except)
  local parts = {}
  for _, s in ipairs(SLOTS) do
    local p = child(path, s)
    if p ~= except and exists(st, live, p) then
      parts[#parts + 1] = s:upper() .. " " .. name_of(st, p)
    end
  end
  return table.concat(parts, "   ")
end

-- Label what is on the stage. The current node's title says where it is and
-- what the keys reach from there. A hint replaces one pane's title until the
-- next key.
local function relabel(st, live, hint, hint_path)
  local path = st.current
  local node = st.nodes[path]
  local crumb = breadcrumb(st, path)
  if live[node.block] and live[node.block].window_id then
    call(st, "set_window_label", { window_id = live[node.block].window_id, label = crumb })
  end
  local label = crumb
  if st.banner and live[st.banner] then
    call(st, "set_block_label", { block_id = st.banner, label = KEY .. "N names this" })
  end
  if st.staged then
    label = KEY .. "S  " .. label .. (node.about and "  ·  " .. node.about or "")
  else
    local group = st.group
    local up = path == group and parent(path) or path ~= group and group or nil
    label = label .. "      " .. KEY .. "  " .. (up and "S " .. name_of(st, up) .. "   " or "")
      .. list_children(st, live, group, path)
    if path ~= group and is_parent(st, live, path) then
      label = label .. "      " .. KEY .. "V opens its " .. count_children(st, live, path)
    end
  end
  if hint and hint_path == path then label = hint end
  call(st, "set_block_label", { block_id = node.block, label = label })
  if not st.staged then return end
  for _, s in ipairs(SLOTS) do
    local p = child(path, s)
    if st.nodes[p] and live[st.nodes[p].block] then
      local kids = count_children(st, live, p)
      call(st, "set_block_label", { block_id = st.nodes[p].block,
        label = hint and hint_path == p and hint
          or KEY .. s:upper() .. "  " .. name_of(st, p) .. (kids > 0 and "  (" .. kids .. " inside)" or "") })
    end
  end
end

-- A node's colour is its own, or that of the nearest node above that has one.
local function color_of(st, path)
  while path do
    if st.nodes[path] and st.nodes[path].color then return st.nodes[path].color end
    path = parent(path)
  end
end

local function dark_mode()
  local r = rex.exec({ "/usr/bin/defaults", "read", "com.superlogical.rex", "Workspace.appearance" })
  local set = r and r.stdout:match("%a+")
  if set == "light" or set == "dark" then return set == "dark" end
  r = rex.exec({ "/usr/bin/defaults", "read", "-g", "AppleInterfaceStyle" })
  return r ~= nil and r.stdout:match("Dark") ~= nil
end

-- Mix a little of a colour into the background, so that text stays readable.
local function tint(color, dark)
  local base = dark and { 0x0d, 0x11, 0x17 } or { 0xff, 0xff, 0xff }
  local amount = dark and 0.28 or 0.16
  local out = "#"
  for i = 1, 3 do
    local c = tonumber(color:sub(2 * i, 2 * i + 1), 16)
    out = out .. ("%02x"):format(math.floor(base[i] + (c - base[i]) * amount + 0.5))
  end
  return out
end

-- The background last given to each block. A reload forgets it, which only
-- means painting again.
local painted = {}

-- Bring every terminal's background up to date. This writes the escape
-- sequence to the terminal's tty, as a program in it would: the app sets
-- its own theme over anything given to set_theme. Call it after save_state,
-- because other keys can run while it waits for commands.
local function paint(st)
  local want, colored = {}, false
  for path, n in pairs(st.nodes) do want[n.block] = color_of(st, path) or false end
  for id, s in pairs(st.empty or {}) do want[id] = color_of(st, child(st.current, s)) or false end
  if st.banner then want[st.banner] = color_of(st, st.group) or false end
  for _, color in pairs(want) do colored = colored or color end
  local dark = colored and dark_mode()

  local pids, by_pid = {}, {}
  for id, color in pairs(want) do
    local hex = color and tint(color, dark) or nil
    if painted[id] ~= hex then
      local r = rex.call("block.method", {
        session_id = st.session_id, block_id = id, method = "process", args = {} })
      if r and r.child then
        pids[#pids + 1] = tostring(r.child.pid)
        by_pid[tostring(r.child.pid)] = { id = id, hex = hex }
      end
    end
  end
  if #pids == 0 then return end

  local ps = must(rex.exec({ "/bin/ps", "-o", "pid=,tty=", "-p", table.concat(pids, ",") }))
  local ttys = {} -- escape sequence -> tee command
  for pid, tty in ps.stdout:gmatch("(%d+)%s+(ttys%d+)") do
    local job = by_pid[pid]
    local seq = job.hex and "\27]11;" .. job.hex .. "\27\\" or "\27]111\27\\"
    ttys[seq] = ttys[seq] or { "/usr/bin/tee" }
    table.insert(ttys[seq], "/dev/" .. tty)
    painted[job.id] = job.hex
  end
  for seq, argv in pairs(ttys) do
    rex.exec(argv, { stdin = seq, stdout = false, timeout = 2 }) -- a paused tty would block
  end
end

-- Stage -------------------------------------------------------------------

local function by_block(st)
  local map = {}
  for path, n in pairs(st.nodes) do map[n.block] = path end
  return map
end

-- The first empty slot at or below a node, nearest level first.
local function free_slot(st, live, from)
  local queue, i = { from }, 1
  while true do
    local path = queue[i]
    for _, s in ipairs(SLOTS) do
      if not exists(st, live, child(path, s)) then return child(path, s) end
    end
    for _, s in ipairs(SLOTS) do queue[#queue + 1] = child(path, s) end
    i = i + 1
  end
end

-- Put a node on the stage, alone or (view) beside its four children, and focus
-- it or the given child. group is the group the keys then work in.
local function show(st, live, path, view, focus_path, group)
  local from = st.current
  local node = ensure(st, live, path)

  -- Whatever is on the stage now. The stage is the window that holds the
  -- node we are leaving; if that is gone, start a new one.
  local stage_window
  local old = st.nodes[from]
  if live[node].placement == "placed" then
    stage_window = live[node].window_id
  elseif old and live[old.block] and live[old.block].placement == "placed" then
    stage_window = live[old.block].window_id
  else
    -- Its terminal has exited, but others may still be beside it.
    for _, b in pairs(live) do stage_window = stage_window or b.window_id end
  end
  local on_stage = {}
  for id, b in pairs(live) do
    if stage_window and b.window_id == stage_window and id ~= st.map then on_stage[#on_stage + 1] = id end
  end

  local filler
  if live[node].placement ~= "placed" then
    local anchor = old and live[old.block] and live[old.block].placement == "placed" and old.block
      or on_stage[1]
    if not anchor then
      -- new_window can't show an existing block, so open it with a filler.
      local w = must(call(st, "new_window", { layout = { block = {
        flavor = SHELL, options = { shell = "none", command = { "/bin/cat" } },
      } } }))
      stage_window, filler, anchor = w.window_id, w.block_ids[1], w.block_ids[1]
    end
    must(call(st, "move_block", { block_id = node, anchor_block_id = anchor }))
  end

  -- Clear the rest of the stage. Splits made by hand become nodes.
  local paths, slots = by_block(st), st.empty or {}
  for _, id in ipairs(on_stage) do
    if id ~= node then
      if id == st.banner then
        must(call(st, "detach_block", { block_id = id }))
      elseif slots[id] then
        rex.call("block.close", { session_id = st.session_id, block_id = id })
        live[id] = nil
      else
        if not paths[id] then st.nodes[free_slot(st, live, st.group)] = { block = id } end
        must(call(st, "detach_block", { block_id = id }))
      end
    end
  end
  if filler then rex.call("block.close", { session_id = st.session_id, block_id = filler }) end
  st.empty = {}

  if view then
    local pane = {}
    for _, s in ipairs(SLOTS) do
      local p = child(path, s)
      if exists(st, live, p) then
        pane[s] = ensure(st, live, p)
      else
        pane[s] = must(call(st, "new_block", { flavor = SHELL, label = KEY .. s:upper() .. " creates",
          options = { shell = "none", command = { program("rtree"), "slot", s, KEY } } })).block_id
        st.empty[pane[s]] = s
      end
    end
    local function place(id, anchor, direction, ratio)
      must(call(st, "move_block", {
        block_id = id, anchor_block_id = anchor, direction = direction, ratio = ratio }))
    end
    place(pane.e, node, "horizontal", 0.5) -- even, as Autobalance wants it
    place(pane.d, pane.e, "vertical", 0.5)
    place(pane.r, pane.e, "horizontal", 0.5)
    place(pane.f, pane.d, "horizontal", 0.5)
  end

  -- A parent has its name in big letters above it. The split starts out even
  -- and is resized after, because Autobalance evens out new splits.
  st.group = group or st.group
  if path == st.group then
    if not (st.banner and live[st.banner]) then
      st.banner = must(call(st, "new_block", { flavor = SHELL, label = "",
        options = { shell = "none", command = { program("rtree"), "banner" } } })).block_id
    end
    must(call(st, "move_block", { block_id = st.banner, anchor_block_id = node,
      direction = "vertical", side = "before", ratio = 0.5 }))
    must(call(st, "resize_pane", { before_block_id = st.banner, after_block_id = node,
      direction = "vertical", ratio = st.banner_ratio or 0.11 }))
  end

  st.current = path
  st.staged = view and true or false
  must(call(st, "focus_block", { block_id = focus_path and st.nodes[focus_path].block or node }))
  relabel(st, live_blocks(st))
end

-- Lay a group out again beside its children, because one came or went. The focus
-- stays on the same terminal, or on the same square if that was an empty one.
local function restage(st, live, path, focused)
  local slot = (st.empty or {})[focused]
  show(st, live, path, true, nil, path)
  if slot then
    local n = st.nodes[child(path, slot)]
    focused = n and n.block
    for id, s in pairs(st.empty) do
      if s == slot then focused = id end
    end
  end
  local now = live_blocks(st)[focused]
  if now and now.window_id then must(call(st, "focus_block", { block_id = focused })) end
end

-- The block that has the focus in the Tree session.
local function focused_block(st)
  local v = must(call(st, "view"))
  for _, w in ipairs(v.windows) do
    if w.window_id == v.active_window_id then return w.focused_block_id end
  end
end

-- Open the tree's state, creating the session the first time.
local function open()
  local st = load_state()
  local sessions = must(rex.call("session.list")).sessions or {}
  if st then
    for _, s in ipairs(sessions) do
      if s.session_id == st.session_id then return st end
    end
  end
  local made = must(rex.call("session.create", { label = SESSION, initial_windows = { {
    layout = { block = { flavor = SHELL, label = "Command", options = { cwd = HOME } } },
  } } }))
  local nodes = { ["/"] = {} }
  nodes["/"].block = made.initial_windows[1].block_ids[1]
  st = { session_id = made.session_id, current = "/", nodes = nodes, empty = {},
    group = "/", view = false, staged = false }
  save_state(st)
  return st
end

-- Go to a node, creating its terminal if there is none. view turns the
-- overview on or off; it stays that way until changed. group is the group to
-- see the node in: a parent is the S of its own group (the default) and also a
-- square in the one above.
local function go(path, view, group)
  local st = open()
  close_map(st)
  local live = live_blocks(st)
  prune(st, live)
  if view ~= nil then st.view = view end
  -- When its server restarts, Rex brings the label back as a plain shell.
  if st.banner and live[st.banner] and at_shell(st, st.banner) then
    must(rex.call("block.close", { session_id = st.session_id, block_id = st.banner }))
    live[st.banner], st.banner = nil, nil
  end
  local block = ensure(st, live, path)
  group = group or is_parent(st, live, path) and path or parent(path)
  local shown = st.view and group or path

  local on = st.staged and st.view and shown == st.current and st.banner and live[st.banner] and live[st.nodes[shown].block]
  local window = on and on.window_id
  if window and live[block].window_id ~= window then
    -- A new square: put it in place of the empty one, without a new layout.
    for id, s in pairs(st.empty) do
      if child(shown, s) == path and live[id] and live[id].window_id == window then
        must(call(st, "move_block", { block_id = block, anchor_block_id = id }))
        rex.call("block.close", { session_id = st.session_id, block_id = id })
        st.empty[id] = nil
        live = live_blocks(st)
        break
      end
    end
  end
  if window and live[block].window_id == window then
    must(call(st, "focus_block", { block_id = block }))
    relabel(st, live)
  else
    show(st, live, shown, st.view, path, group)
  end
  save_state(st)
  paint(st)
  return st
end

-- Turn a node into a parent: a new terminal takes its place, and what was
-- running there becomes that terminal's first child. The name moves with the
-- terminal; the colour stays, so that the whole group has it.
local function promote(path)
  local st = open()
  local live = live_blocks(st)
  prune(st, live)
  if is_parent(st, live, path) then
    relabel(st, live, "This is already a parent", path)
    return path
  end
  local n = st.nodes[path]
  local inner = child(path, "e")
  local cwd = cwd_of(st, path)
  st.nodes[inner] = n
  st.nodes[path] = { color = n.color, block = "" }
  n.color = nil
  if st.current == path then st.current = inner end
  ensure(st, live, path, cwd)
  save_state(st)
  go(inner, true)
  return inner
end

-- Keys --------------------------------------------------------------------
-- The terminals of a group are S, the parent, and E R D F, its children. The
-- keys switch between them, and always mean the terminals of the group on
-- screen. V on a child that is itself a parent opens its group, and S on the
-- parent goes up a group. Only ⌥⇧S adds a level.
--
-- Outside the Tree session these return false, so the key goes to the
-- terminal as usual.

local function bind(key, move)
  rex.bind(key, function(ctx)
    local st = load_state()
    if not st or ctx.session_id ~= st.session_id then return false end
    if st.map and ctx.block_id == st.map then return false end -- the map has its own keys
    move(st, live_blocks(st), here(st, ctx.block_id), ctx.block_id)
    return true
  end)
end

for _, s in ipairs(SLOTS) do
  bind(MOD .. "+" .. s, function(st)
    go(child(st.group, s), nil, st.group)
  end)
end

bind(MOD .. "+s", function(st, _, _, block_id)
  local n = st.nodes[st.group]
  local on_parent = n and n.block == block_id
  local group = on_parent and parent(st.group) or st.group
  go(group, nil, group)
end)

bind(MOD .. "+v", function(st, live, at)
  -- On a child that is a parent, open its group. Otherwise switch the overview.
  if at ~= st.group and is_parent(st, live, at) then return go(at, true, at) end
  go(at, not st.staged, st.group)
end)
bind(MOD .. "+shift+s", function(_, _, at) promote(at) end)

-- These ask a question, which only an action can do. An action can't decline
-- a key, so outside the tree and on the map they type it into the terminal.
local function in_tree(ctx, letter)
  local st = load_state()
  local on_map = st and st.map and ctx.block_id == st.map
  if st and ctx.session_id == st.session_id and not on_map then return true end
  if ctx.origin == "key" then
    -- With ctrl, a terminal gets the letter's control character. The map wants
    -- the letter itself.
    if MOD == "ctrl+alt" and not on_map then
      letter = letter == "/" and "\31" or string.char(letter:byte() % 32)
    end
    rex.call("block.method", { session_id = ctx.session_id, block_id = ctx.block_id,
      method = "write", args = { data = "\27" .. letter } })
  end
  return false
end

rex.bind(MOD .. "+n", "tree_name")
rex.bind(MOD .. "+g", "tree_map")
rex.bind(MOD .. "+/", "tree_map", { search = true })

rex.action{
  name = "tree_promote", title = "Tree: Make This a Parent", args = { path = "string?" },
  run = function(ctx, args)
    local st = open()
    local path = args.path and check_path(args.path) or here(st, ctx.block_id)
    if not st.nodes[path] then error("no node at " .. path, 0) end
    return { path = promote(path) }
  end,
}

rex.action{
  name = "tree_map", title = "Tree: Map, Jump to a Node", keywords = "find go where search",
  description = "Shows the whole tree over the stage, or closes it. bin/rtree-map draws it and handles its keys.",
  args = { search = "boolean?" },
  run = function(ctx, args)
    local st = load_state()
    -- On the map, ⌥/ goes to the map itself, which starts a search.
    local on_map = st and st.map and ctx.block_id == st.map and not args.search
    if not on_map and not in_tree(ctx, args.search and "/" or "g") then return end
    st = open()
    local live = live_blocks(st)
    if st.map and live[st.map] then
      close_map(st)
      return save_state(st)
    end
    local at = here(st, ctx.block_id)
    local stage = live[st.nodes[st.current].block]
    local made = must(call(st, "new_layer", {
      window_id = stage and stage.window_id, bounds = { 0.05, 0.05, 0.9, 0.9 }, focus = true,
      layout = { block = { flavor = SHELL, label = "Map", options = {
        shell = "none", command = { program("rtree-map"), args.search and "--search" or nil } } } },
    }))
    st.map, st.map_at = made.block_ids[1], at
    save_state(st)
  end,
}

rex.action{
  name = "tree_info", title = "Tree: Describe Every Node",
  description = "Used by the map, the label and rtree check: what each node is called, what runs there, and its state.",
  -- unused and agents ask for more: what is unused, and how to resume the agents.
  args = { under = "string?", unused = "boolean?", agents = "boolean?" },
  run = function(_, args)
    local st = open()
    local live = live_blocks(st)
    local nodes = {}
    for path, n in pairs(st.nodes) do
      if within(path, args.under or "/") and (path == "/" or exists(st, live, path)) then
        local node = { path = path, name = name_of(st, path), named = n.name ~= nil, color = n.color, about = n.about,
          alive = live[n.block] ~= nil }
        if live[n.block] then
          local function ask(method)
            return rex.call("block.method", {
              session_id = st.session_id, block_id = n.block, method = method, args = {} }) or {}
          end
          local fg = ask("process").foreground
          node.cwd = fg and fg.cwd
          node.program = fg and not SHELLS[fg.name] and fg.name or nil
          node.title = ask("title").title
          node.status = ask("program_status").records
          node.state = node.status and node.status[1] and node.status[1].state
          if args.agents then node.resume = ask("program_resume_records").records end
        end
        if args.unused then
          node.blank = unused(st, live, path, true)
          node.unused = node.blank and unused(st, live, path)
        end
        nodes[#nodes + 1] = node
      end
    end
    return { at = st.map_at or st.current, nodes = nodes, cleaning = live[st.cleaner or ""] ~= nil }
  end,
}

rex.action{
  name = "tree_banner", title = "Tree: Resize the Label", args = { ratio = "number" },
  description = "Used by the label itself, to keep its height.",
  run = function(_, args)
    local st = open()
    st.banner_ratio = math.max(0.02, math.min(0.5, args.ratio))
    save_state(st)
    call(st, "resize_pane", { before_block_id = st.banner, after_block_id = st.nodes[st.current].block,
      direction = "vertical", ratio = st.banner_ratio })
  end,
}

rex.action{
  name = "tree_tidy", title = "Tree: Close Unused Terminals",
  args = { path = "string?", confirmed = "boolean?", named = "boolean?" },
  description = "Closes nodes where nothing was ever typed, with no name, color or used node below them.",
  run = function(_, args)
    local top = check_path(args.path or "/")
    local function find()
      local st = open()
      local live = live_blocks(st)
      prune(st, live)
      local focused = focused_block(st)
      local close = {}
      -- True if this node and all below it can go.
      local function visit(path)
        local all = true
        for _, s in ipairs(SLOTS) do
          if exists(st, live, child(path, s)) and not visit(child(path, s)) then all = false end
        end
        local n = st.nodes[path]
        if not all or not n or path == top or path == st.current or n.block == focused then return false end
        if live[n.block] then
          if not unused(st, live, path, args.named) then return false end
          close[#close + 1] = path
        end
        return true
      end
      visit(top)
      return st, live, close, focused
    end
    local st, live, close, focused = find()
    save_state(st)
    if #close == 0 then return { closed = {} } end
    if not args.confirmed then
      local answer = rex.ui.pick{ title = "Close " .. #close .. " unused terminals?", items = {
        { id = "yes", title = "Close " .. #close .. " unused terminals" },
        { id = "no", title = "Keep them" } } }
      if answer ~= "yes" then return end
      st, live, close, focused = find()
    end
    local on_stage = false
    for _, path in ipairs(close) do
      local id = st.nodes[path].block
      on_stage = on_stage or parent(path) == st.current
      must(rex.call("block.close", { session_id = st.session_id, block_id = id }))
      live[id] = nil
    end
    prune(st, live)
    if st.staged and on_stage then restage(st, live, st.current, focused) end
    save_state(st)
    relabel(st, live_blocks(st))
    paint(st)
    return { closed = close }
  end,
}

rex.action{
  name = "tree_cleanup", title = "Tree: Clean Up This Node and Below", keywords = "tidy summarise agent",
  description = "Starts an agent in the background that follows skill/cleanup.md, unless one is still at it.",
  args = { path = "string?", scheduled = "boolean?" },
  run = function(ctx, args)
    local st = open()
    local path = args.scheduled and "/" or args.path and check_path(args.path) or here(st, ctx.block_id)
    if not st.nodes[path] then error("no node at " .. path, 0) end
    local busy = st.cleaner and live_blocks(st)[st.cleaner]
    if args.scheduled and (busy or not CLEANUP) then
      save_state(st)
      return { started = false }
    end
    if busy then error("a clean-up is still running", 0) end
    st.cleaner = must(call(st, "new_block", { flavor = SHELL, label = "Clean-up", options = {
      shell = "none", command = { program("rtree"), "cleaner", st.nodes[path].block } } })).block_id
    save_state(st)
    return { started = true }
  end,
}

-- Actions, for the palette and for bin/rtree ------------------------------

rex.action{
  name = "tree_open", title = "Tree: Open", keywords = "tree command overview",
  run = function(ctx)
    local st = open()
    if not st.banner then
      must(rex.call("session.attach", { session_id = st.session_id }))
      st = go(st.current)
    end
    if ctx.client_id then rex.client.queue("session.select", { session_id = st.session_id }) end
    return { session_id = st.session_id }
  end,
}

rex.action{
  name = "tree_go", title = "Tree: Go to Node", args = { path = "string", view = "boolean?" },
  run = function(_, args)
    local st = open()
    if not exists(st, live_blocks(st), check_path(args.path)) then error("no node at " .. args.path, 0) end
    return { current = go(args.path, args.view).current }
  end,
}

rex.action{
  name = "tree_new", title = "Tree: Create Node in Background",
  args = { path = "string", name = "string?", cwd = "string?", reuse = "boolean?" },
  run = function(_, args)
    local path = check_path(args.path)
    local st = open()
    local live = live_blocks(st)
    prune(st, live)
    if exists(st, live, path) then
      local n = st.nodes[path]
      if not (args.reuse and n and live[n.block] and blank(st, n.block)) then error(path .. " already exists", 0) end
      n.name = args.name or n.name
      save_state(st)
      relabel(st, live)
      return { path = path, block_id = n.block, reused = true }
    end
    if not exists(st, live, parent(path)) then error("no node at " .. parent(path), 0) end
    st.nodes[path] = nil
    local block = ensure(st, live, path, args.cwd)
    st.nodes[path].name = args.name
    if parent(path) == st.current and st.staged then
      restage(st, live, st.current, focused_block(st))
    end
    save_state(st)
    paint(st)
    return { path = path, block_id = block }
  end,
}

-- Move only a parent's own terminal into an empty slot below it. A new terminal
-- takes its place, with the name, color and description, which are the area's.
local function step_down(st, live, from, to)
  local n, focused, cwd = st.nodes[from], focused_block(st), cwd_of(st, from)
  local block = n.block
  if not live[block] then error("no terminal at " .. from, 0) end
  st.nodes[to], n.block = { block = block }, ""
  ensure(st, live, from, cwd)
  if st.current == from then
    -- It is on the stage, so the stage goes with it, as when promoting.
    st.current = to
    save_state(st)
    st = go(to)
    local now = live_blocks(st)[focused]
    if now and now.window_id then must(call(st, "focus_block", { block_id = focused })) end
    return
  end
  if st.staged and parent(from) == st.current then
    restage(st, live, focused == block and from or st.current, focused)
  end
  save_state(st)
  relabel(st, live_blocks(st))
  paint(st)
end

rex.action{
  name = "tree_move", title = "Tree: Move a Node and Everything Below It",
  description = "Changes only paths: every terminal keeps running, with its name and own color.",
  -- alone: see step_down. idle: refuse if a working agent would lose its path, or
  -- those it uses. by: the node that asks, which is always working.
  args = { from = "string", to = "string", alone = "boolean?", idle = "boolean?", by = "string?" },
  run = function(_, args)
    local from, to = check_path(args.from), check_path(args.to)
    local st = open()
    local live = live_blocks(st)
    prune(st, live)
    if from == "/" and not args.alone then error("the top of the tree can't move", 0) end
    if not exists(st, live, from) then error("no node at " .. from, 0) end
    -- An unused terminal gives up its place to its only child.
    local replaces = parent(from) == to and count_children(st, live, to) == 1 and unused(st, live, to)
      and st.current ~= to and st.nodes[to].block ~= focused_block(st)
    if exists(st, live, to) and not replaces then error(to .. " already exists", 0) end
    if args.alone and parent(to) ~= from then error("alone, a terminal only moves to a slot of its own", 0) end
    if within(to, from) and not args.alone then error(to .. " is inside " .. from, 0) end
    if to ~= "/" and not exists(st, live, parent(to)) then error("no node at " .. parent(to), 0) end
    if args.idle then
      for path in pairs(st.nodes) do
        local state = path ~= args.by and (args.alone and path == from or not args.alone and within(path, from)
          or path ~= from and within(from, path)) and state_of(st, path)
        if state == "working" or state == "running" then error(path .. " is " .. state .. ", so nothing moved", 0) end
      end
    end
    if args.alone then
      step_down(st, live, from, to)
      return { path = to }
    end

    local function moved(path)
      if path and within(path, from) then return to .. path:sub(#from + 1) end
      return path
    end
    local nodes = {}
    for path, n in pairs(st.nodes) do
      if path ~= to then nodes[moved(path)] = n end
    end
    if replaces then
      local id = st.nodes[to].block
      if live[id] then must(rex.call("block.close", { session_id = st.session_id, block_id = id })) end
      live[id] = nil
    end
    -- One terminal alone on the stage keeps its place. If it is the one that
    -- moved, its group is now the one above its new path.
    local alone_in_group = st.current == from and st.group ~= from
    st.nodes, st.current, st.map_at = nodes, moved(st.current), moved(st.map_at)
    st.group = alone_in_group and parent(to) or moved(st.group)

    if st.staged and (parent(from) == st.current or parent(to) == st.current) then
      -- The group on the stage lost or gained a child. If the user is in the
      -- terminal that left, go with it, so that typing still reaches it.
      local focused = focused_block(st)
      local follow = nodes[to] and nodes[to].block == focused
      restage(st, live, follow and parent(to) or st.current, focused)
    end
    save_state(st)
    relabel(st, live_blocks(st))
    paint(st)
    return { path = to }
  end,
}

rex.action{
  name = "tree_name", title = "Tree: Name This Node", args = { path = "string?", name = "string?" },
  run = function(ctx, args)
    if not args.path and not in_tree(ctx, "n") then return end
    local st = open()
    local path = args.path and check_path(args.path) or here(st, ctx.block_id)
    if not st.nodes[path] then error("no node at " .. path, 0) end
    local name = args.name or rex.ui.input{ title = "Name for " .. breadcrumb(st, path), value = st.nodes[path].name }
    if not name then return end
    st = open() -- the prompt may have been open for a while
    st.nodes[path].name = name ~= "" and name or nil
    save_state(st)
    relabel(st, live_blocks(st))
    return { path = path, name = name }
  end,
}

rex.action{
  name = "tree_about", title = "Tree: Describe This Node", args = { path = "string?", text = "string?" },
  description = "One line on what the node and those below it are for. The label and the map show it.",
  run = function(ctx, args)
    local st = open()
    local path = args.path and check_path(args.path) or here(st, ctx.block_id)
    if not st.nodes[path] then error("no node at " .. path, 0) end
    local text = args.text or rex.ui.input{ title = "What " .. breadcrumb(st, path) .. " is for", value = st.nodes[path].about }
    if not text then return end
    st = open() -- the prompt may have been open for a while
    st.nodes[path].about = text ~= "" and text or nil
    save_state(st)
    relabel(st, live_blocks(st))
    return { path = path, about = text }
  end,
}

rex.action{
  name = "tree_color", title = "Tree: Color This Node and Below",
  args = { path = "string?", color = "string?" },
  run = function(ctx, args)
    local st = open()
    local path = args.path and check_path(args.path) or here(st, ctx.block_id)
    if not st.nodes[path] then error("no node at " .. path, 0) end
    local color = args.color
    if not color then
      color = rex.ui.input{ title = "Color for " .. path .. ", as #RRGGBB (empty for none)",
        value = st.nodes[path].color }
      if not color then return end
      st = open() -- the prompt may have been open for a while
    end
    if color ~= "" and not color:match("^#%x%x%x%x%x%x$") then error("bad color " .. color, 0) end
    st.nodes[path].color = color ~= "" and color or nil
    save_state(st)
    -- Paint again even if nothing changed: a program may have reset the color.
    for p, n in pairs(st.nodes) do
      if within(p, path) then painted[n.block] = "?" end
    end
    paint(st)
    return { path = path, color = st.nodes[path].color }
  end,
}
