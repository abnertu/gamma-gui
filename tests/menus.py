"""Synthetic menu scripts in the format of the game and of the Mod Configuration Menu."""

from conftest import SCRIPTS, write

from gamma_gui.core.catalog import Catalog, Option
from gamma_gui.core.install import Install
from gamma_gui.core.settings import Key, Settings

BUILT_IN = """
options = {}
function curr_name() return level.name() end
function func_name() end
function init_opt_base()
  options = {
    { id= "video", gr={
      { id= "basic", sh=true, gr={
        { id= "title", type= "title", text= "ui_title" },
        { id= "framelimit", type= "track", val= 2, cmd= "r__framelimit", min= 0, max= 500, step= 2 },
        { id= "v_sync", type= "check", val= 1, cmd= "rs_v_sync" },
        { id= "msaa", type= "list", val= 0, cmd= "r3_msaa", content= {{"st_opt_off","off"},{"2x","x2"}} },
        { id= "screen_mode", type= "radio_h", val= 2, curr= {curr_name}, functor= {func_name} },
      }},
    }},
    { id= "player", sh=true, gr={
      { id= "name", type= "input", val= 0, curr= {curr_name}, functor= {func_name} },
      { id= "applied", type= "check", val= 1, def= true, functor= {func_name} },
      { id= "title", type= "input", val= 0, def= "x" },
      { id= "damage", type= "track", val= 2, def= 1, min= 0.5, max= 2, step= 0.1 },
    }},
  }
end
"""

SHADERS = """
function on_mcm_load()
  return { id= "ssr", sh=true, gr={
    { id= "quality_mcm", type= "list", val= 2, def= 0, restart= true, content= {{0,"low"},{2,"high"}} },
    { id= "other_mcm", type= "check", val= 1, def= false, restart= true },
  }}, "ssfx_module"
end
"""


def add_script(install: Install, name: str, text: str) -> None:
    write(install.gamma / "mods/Values" / SCRIPTS / f"{name}.script", text.encode())


def add_menus(install: Install) -> None:
    add_script(install, "ui_options", BUILT_IN)
    add_script(install, "ssfx_ssr_mcm", SHADERS)


def load(install: Install) -> Catalog:
    return Catalog.load(Settings.load(install))


def option(catalog: Catalog, path: str) -> Option:
    return catalog.option(Key.parse(path))
