# GAMMA GUI

Configure [S.T.A.L.K.E.R. GAMMA](https://github.com/Grokitach/Stalker_GAMMA) on Linux without starting the game.

![Python](https://img.shields.io/badge/Python-3.14%2B-3776AB?logo=python&logoColor=white)

- Change the options of the game and of its mods in one window, with search, limits and defaults.
- Apply a preset, such as `SSS High`, and see each change before you save it.
- Add ReShade presets, select one and remove the files again.
- Each save makes a backup of both settings files first.

GAMMA GUI is not an official part of GAMMA. It works with an installed GAMMA and does not install the game.

## Install

You need an installed GAMMA with Mod Organizer 2, and these packages. The names are from Arch Linux:

```bash
sudo pacman -S --needed python uv just git gcc pkgconf gtk4 libadwaita gobject-introspection-runtime luajit bubblewrap
```

Python must be version 3.14 or later. Then run this command in a clone of this repo:

```bash
just install
```

It installs the app for your user, with an entry in the application menu. Run it again after an update of the clone.

To remove the app, run `just uninstall`. Your settings, presets and backups stay. If you added ReShade files, remove them on the ReShade page first.

## Use the window

1. Close the game. Mod Organizer 2 can stay open.
2. Start `GAMMA GUI` from the application menu.
3. Choose the folder of Anomaly and the folder of GAMMA. The app asks for them one time.
4. Change the options, then select `Save`. The next start of the game uses the values.

The menu in the title bar changes the language and the game folder. The names of the options come from the game.

### Presets

The page `Presets` applies a group of values. You can also store your own changes as a preset, and exchange presets as files.

### ReShade

The page `ReShade` adds the files of the app to the ReShade that GAMMA installs:

| Preset | Look |
|---|---|
| `ClearZone` | clear image with small changes |
| `OptimalZone` | balance of clarity and mood |
| `CineZone` | film look with grain |
| `VividZone` | rich colors |
| `DeepZone` | calm colors with deep light and shadow |

The list also shows the presets of GAMMA. The app names each shader or texture that a preset does not find.

The part `ReShade of GAMMA` compares the ReShade in the game with the copy that GAMMA keeps. It adds missing files or installs ReShade again. Your edited presets and replaced files are kept. It does not update ReShade.

If a mod in Mod Organizer 2 holds ReShade files, turn it off first. The game reads the files of the mod instead.

### Move to another computer

1. On the old computer, select `Export all settings…` in the menu of the title bar. The app writes one ZIP file.
2. On the new computer, install GAMMA and start it one time.
3. Select `Import all settings…`. The app lists each change before it writes.

The file holds the settings, the key bindings, your presets and your ReShade files. It does not hold saved games. The settings of the screen, the graphics card and the sound device stay as they are, unless you turn on their switch.

## Use the command line

`just install` puts `gamma-gui` in `~/.local/bin`. The commands use the folders that you chose in the window:

```bash
gamma-gui status
gamma-gui get user:r__framelimit
gamma-gui set user:r__framelimit 100
gamma-gui preset show "SSS High"
```

Read [the commands](docs/reference/commands.md) for all of them.

## Files

The app keeps its own files in these folders. A set `XDG_CONFIG_HOME`, `XDG_STATE_HOME`, `XDG_DATA_HOME` or `XDG_CACHE_HOME` changes the first part.

| Folder | Content |
|---|---|
| `~/.config/gamma-gui` | [configuration](docs/reference/configuration.md) and your presets |
| `~/.local/state/gamma-gui` | backups, the list of added ReShade files, the files that a reinstall replaced (`reshade/replaced`) and the places of the game |
| `~/.local/share/gamma-gui` | ReShade files that you imported or edited |
| `~/.cache/gamma-gui` | menus of the mods, read again when it is missing |

The app also puts the file `gamma-gui.id` in `anomaly/appdata`. With it, the app finds the backups and the ReShade files again after you move the game folder.

The [built-in presets](docs/reference/presets.md) are a part of the app.

## Security

The menus of the mods are Lua scripts. The app runs them to read the options, inside a `bubblewrap` sandbox.

## License

GAMMA GUI has the [GNU General Public License, version 3](LICENSE). Some [ReShade files](src/gamma_gui/reshade/README.md) and the [icon](data/README.md) come from other projects.
