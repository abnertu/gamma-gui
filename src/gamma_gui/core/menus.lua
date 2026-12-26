-- Build one option menu without the game and print it as JSON.
-- Usage: luajit menus.lua <folder with the scripts> <script name> <builtin|mods>
-- The Python side runs this file inside bubblewrap. The limits below only keep honest scripts working.

-- Compiled loops would skip nothing here, but the interpreter keeps the time of a menu predictable.
jit.off()

local folder, menu, mode = arg[1], arg[2], arg[3]
local open, write = io.open, io.write
local compile, set_environment = loadstring, setfenv

-- A stand-in for each part of the game that does not exist here. It accepts every use.
local stand_ins = setmetatable({}, { __mode = "k" })
local stand_in

-- Marks each text that contains a stand-in. The menu would otherwise show an invented value as a real one.
local MARK = "\1"

local function unknown()
  return stand_in("value")
end

local function never()
  return false
end

function stand_in(name)
  local object = {}
  stand_ins[object] = true

  return setmetatable(object, {
    __index = function(_, key)
      return stand_in(name .. "." .. tostring(key))
    end,
    __call = function()
      return stand_in(name .. "()")
    end,
    __concat = function(left, right)
      return tostring(left) .. tostring(right)
    end,
    __tostring = function()
      return MARK .. name
    end,
    __add = unknown,
    __sub = unknown,
    __mul = unknown,
    __mod = unknown,
    __pow = unknown,
    __unm = unknown,
    __div = unknown,
    __lt = never,
    __le = never,
  })
end

local function is_table(value)
  return type(value) == "table" and not stand_ins[value]
end

local function nothing() end

-- The globals of a script: the safe part of Lua, and the helpers that the packed _g.script defines.
local globals = {
  assert = assert,
  error = error,
  getmetatable = getmetatable,
  math = math,
  next = next,
  os = { clock = os.clock, date = os.date, time = os.time },
  pcall = pcall,
  print = nothing,
  printf = nothing,
  rawget = rawget,
  rawset = rawset,
  select = select,
  setmetatable = setmetatable,
  string = string,
  table = table,
  tostring = tostring,
  type = type,
  unpack = unpack,
  MODDED_EXES_VERSION = 20990101,
}
globals._G = globals

function globals.pairs(value)
  if is_table(value) then
    return pairs(value)
  end

  return nothing
end

function globals.ipairs(value)
  if is_table(value) then
    return ipairs(value)
  end

  return nothing
end

function globals.tonumber(value, base)
  if stand_ins[value] then
    return value
  end

  return tonumber(value, base)
end

local current = menu

function globals.script_name()
  return current
end

function globals.get_modded_exes_version()
  return globals.MODDED_EXES_VERSION
end

function globals.round_idp(value, digits)
  if type(value) ~= "number" then
    return 0
  end

  local scale = 10 ^ (digits or 0)

  return math.floor(value * scale + 0.5) / scale
end

function globals.clamp(value, low, high)
  if type(value) ~= "number" then
    return low
  end

  return math.min(math.max(value, low), high)
end

function globals.size_table(value)
  local size = 0

  for _ in globals.pairs(value) do
    size = size + 1
  end

  return size
end

function globals.is_empty(value)
  return not is_table(value) or next(value) == nil
end

function globals.is_not_empty(value)
  return not globals.is_empty(value)
end

function globals.copy_table(target, source)
  for key, value in globals.pairs(source) do
    if is_table(value) then
      target[key] = {}
      globals.copy_table(target[key], value)
    else
      target[key] = value
    end
  end
end

function globals.dup_table(source)
  local copy = {}
  globals.copy_table(copy, source)

  return copy
end

function globals.spairs(value, order)
  local keys = {}

  for key in globals.pairs(value) do
    keys[#keys + 1] = key
  end

  table.sort(keys, function(left, right)
    if type(order) == "function" then
      return order(value, left, right)
    end

    return tostring(left) < tostring(right)
  end)

  local position = 0

  return function()
    position = position + 1

    if keys[position] ~= nil then
      return keys[position], value[keys[position]]
    end
  end
end

function globals.str_explode(text, separator, plain)
  local parts, start = {}, 1
  text = tostring(text)

  while true do
    local first, last = text:find(separator, start, plain)

    if not first or last < first then
      parts[#parts + 1] = text:sub(start)

      return parts
    end

    parts[#parts + 1] = text:sub(start, first - 1)
    start = last + 1
  end
end

function globals.device()
  return { width = 1920, height = 1080, fov = 80 }
end

function globals.time_global()
  return 0
end

function globals.get_console_cmd(_, name)
  -- The menu shows different options for older renderers. GAMMA supports only this one.
  return name == "renderer" and "renderer_r4" or stand_in("console")
end

function globals.ini_file()
  return setmetatable({}, {
    __index = function(_, key)
      if tostring(key):match("^r_") or tostring(key):match("^line") then
        return nothing
      end

      return never
    end,
  })
end

globals.ini_file_ex = globals.ini_file

-- The scripts and the names that the menu asked for. The cache compares them on the next start.
local loaded, asked = {}, {}

local function load_script(name)
  if loaded[name] ~= nil then
    return loaded[name]
  end

  asked[name] = true

  -- A name with other characters could leave the folder.
  local file = name:match("^[%w_]+$") and open(folder .. "/" .. name:lower() .. ".script", "rb")

  if not file then
    return nil
  end

  local text = file:read("*a")
  file:close()

  local environment = setmetatable({}, { __index = globals })
  environment.this = environment
  loaded[name] = environment

  -- Compiled Lua can break out of the interpreter, so only text is accepted.
  if text:byte(1) == 27 then
    environment.__failure = "compiled script"

    return environment
  end

  local chunk, failure = compile(text, "=" .. name)

  if chunk then
    local before = current
    current = name
    set_environment(chunk, environment)
    local ok, message = pcall(chunk)
    failure = not ok and message or nil
    current = before
  end

  rawset(environment, "__failure", failure)

  return environment
end

setmetatable(globals, {
  __index = function(_, name)
    if type(name) ~= "string" then
      return nil
    end

    local script = load_script(name)

    if script then
      return script
    end

    -- Menus ask in this way whether another mod is installed.
    if name:match("_mcm$") then
      return nil
    end

    return stand_in(name)
  end,
})

local function encode(value)
  local kind = type(value)

  if kind == "boolean" then
    return tostring(value)
  end

  if kind == "number" then
    return value == value and math.abs(value) < 1e300 and ("%.14g"):format(value) or "null"
  end

  if kind ~= "string" or value:find(MARK, 1, true) then
    return "null"
  end

  return '"'
    .. value:gsub('[%c"\\\128-\255]', function(character)
      return ("\\u%04x"):format(character:byte())
    end)
    .. '"'
end

-- An option can name a function and its arguments in place of a value.
local function resolve(value)
  if is_table(value) and type(value[1]) == "function" then
    local ok, result = pcall(unpack(value))

    if ok then
      return result
    end

    return nil
  end

  return value
end

local function encode_choices(content)
  content = resolve(content)

  if not is_table(content) then
    return "null"
  end

  local choices = {}

  for _, choice in ipairs(content) do
    if not is_table(choice) or encode(choice[1]) == "null" then
      return "null"
    end

    choices[#choices + 1] = "[" .. encode(choice[1]) .. "," .. encode(choice[2]) .. "]"
  end

  return "[" .. table.concat(choices, ",") .. "]"
end

local option_types =
  { check = true, input = true, key_bind = true, list = true, radio_h = true, radio_v = true, track = true }
local fields = { "type", "val", "cmd", "min", "max", "step", "prec", "hint" }
local options, groups = {}, {}

local function add_option(option, path)
  -- Without its real path, an option belongs to no value of the settings files.
  if encode(path) == "null" then
    return
  end

  local parts = { '"path":' .. encode(path) }

  for _, field in ipairs(fields) do
    parts[#parts + 1] = ('"%s":%s'):format(field, encode(option[field]))
  end

  local available = resolve(option.precondition)
  parts[#parts + 1] = '"def":' .. encode(resolve(option.def))
  parts[#parts + 1] = '"content":' .. encode_choices(option.content)
  parts[#parts + 1] = '"curr":' .. tostring(option.curr ~= nil)
  parts[#parts + 1] = '"functor":' .. tostring(option.functor ~= nil)
  parts[#parts + 1] = '"restart":' .. tostring(option.restart == true)
  parts[#parts + 1] = '"no_str":' .. tostring(option.no_str == true)
  parts[#parts + 1] = '"available":' .. tostring(available ~= false)
  options[#options + 1] = "{" .. table.concat(parts, ",") .. "}"
end

local function walk(node, path, depth)
  if not is_table(node) or depth > 8 then
    return
  end

  local id, children = rawget(node, "id"), rawget(node, "gr")
  local own_path = path

  if id ~= nil then
    own_path = path == "" and tostring(id) or path .. "/" .. tostring(id)
  end

  if is_table(children) then
    if id ~= nil and encode(own_path) ~= "null" then
      groups[#groups + 1] = "[" .. encode(own_path) .. "," .. encode(node.text) .. "]"
    end

    for _, child in ipairs(children) do
      walk(child, own_path, depth + 1)
    end
  elseif id ~= nil and option_types[rawget(node, "type")] then
    add_option(node, own_path)
  elseif id == nil then
    for _, child in ipairs(node) do
      walk(child, path, depth + 1)
    end
  end
end

local script = load_script(menu)
local ok, tree, collection

if mode == "builtin" then
  ok, tree = pcall(function()
    script.init_opt_base()

    return script.options
  end)
elseif script and rawget(script, "on_mcm_load") then
  ok, tree, collection = pcall(script.on_mcm_load, {})
else
  -- A script can end in mcm without a menu. Only a failure is worth a report.
  tree = script and rawget(script, "__failure")
  ok = not tree
end

if ok then
  walk(tree, type(collection) == "string" and collection or "", 0)
end

local names = {}

for name in pairs(asked) do
  names[#names + 1] = encode(name)
end

write(
  '{"error":',
  ok and "null" or encode(tostring(tree)),
  ',"asked":[',
  table.concat(names, ","),
  '],"groups":[',
  table.concat(groups, ","),
  '],"options":[',
  table.concat(options, ","),
  "]}\n"
)
