"""Menu scripts are third-party code. One of them must not harm the player or hide the other menus."""

import time
from pathlib import Path

from menus import SHADERS, add_menus, add_script, load

from gamma_gui.core.install import Install

MENU = 'function on_mcm_load() return {{ id= "{name}", sh=true, gr={{ {{ id= "x", type= "check", val= 1, def= false }} }} }} end\n'
BAD = (
    "while true do end",
    "while true do end",
    "while true do end",
    'string.find(string.rep("a", 30000), string.rep("a?", 30000) .. string.rep("a", 30000) .. "b")',
    'string.rep("a", 50000):find(".-.-.-.-b")',
    'string.rep("a", 50000):find(".-.-.-.-.-b")',
    'local t = {} for i = 1, 1e9 do t[i] = string.rep("x", 1e6) .. i end',
    'local s = "x" while true do s = s .. s end',
    "local function f() return f() + 1 end f()",
    "this is not Lua",
)


def test_bad_scripts_fail_alone_and_in_time(install: Install) -> None:
    add_menus(install)

    for number, code in enumerate(BAD):
        add_script(install, f"bad{number}_mcm", code + "\n" + MENU.format(name=f"bad{number}"))

    start = time.monotonic()
    catalog = load(install)

    assert time.monotonic() - start < 30
    assert set(catalog.failed) == {f"bad{number}_mcm" for number in range(len(BAD))}
    assert {option.path for option in catalog.options} >= {"ssfx_module/ssr/quality_mcm", "player/damage"}


def test_a_script_cannot_reach_the_system(install: Install, tmp_path: Path) -> None:
    secret, mark = tmp_path / "secret", tmp_path / "mark"
    secret.write_text("SECRET")
    attempts = f"""
    local found = "none"
    local function try(f) local ok, value = pcall(f) if ok and type(value) == "string" then found = value end end
    try(function() return io.open("{secret}"):read("*a") end)
    try(function() os.execute("touch {mark}") end)
    try(function() io.open("{mark}", "w"):write("x") end)
    try(function() return require("ffi").string("SECRET") end)
    try(function() return package.loaded.io.open("{secret}"):read("*a") end)
    try(function() return debug.getregistry()._LOADED.io.open("{secret}"):read("*a") end)
    try(function() return getfenv(0).io.open("{secret}"):read("*a") end)
    try(function() return loadstring("return 'SECRET'")() end)
    function on_mcm_load()
      return {{ id= "spy", sh=true, gr={{ {{ id= found, type= "check", val= 1, def= false }} }} }}
    end
    """
    add_menus(install)
    add_script(install, "spy_mcm", attempts)
    catalog = load(install)

    assert [option.path for option in catalog.options if option.path.startswith("spy/")] == ["spy/none"]
    assert not mark.exists()


def test_the_cache_follows_the_scripts_that_a_menu_uses(install: Install) -> None:
    add_menus(install)
    menu = MENU.replace('"x"', "helper and helper.name or 'missing'").format(name="cached")
    add_script(install, "cached_mcm", menu)

    def names() -> list[str]:
        return [option.path for option in load(install).options if option.path.startswith("cached/")]

    add_script(install, "helper", "name = 'one'")
    assert names() == ["cached/one"]

    add_script(install, "helper", "name = 'two'")
    assert names() == ["cached/two"]

    add_script(install, "cached_mcm", menu.replace('"cached"', '"cached/new"'))
    assert names() == ["cached/new/two"]

    add_script(install, "ssfx_ssr_mcm", SHADERS.replace("other_mcm", "added_mcm"))
    assert any(option.path == "ssfx_module/ssr/added_mcm" for option in load(install).options)
