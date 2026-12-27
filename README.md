# GAMMA GUI

Install, update and configure [S.T.A.L.K.E.R. GAMMA](https://github.com/Grokitach/Stalker_GAMMA) on Linux without starting the game.

[![Python](https://img.shields.io/badge/dynamic/toml?url=https%3A%2F%2Fraw.githubusercontent.com%2Fabnertu%2Fgamma-gui%2Fmain%2Fpyproject.toml&query=%24.project%5B%27requires-python%27%5D&label=Python&color=3776AB&logo=python&logoColor=white)](https://www.python.org/)

- Change the options of the game and of its mods in one window, with search, limits and defaults.
- Apply a preset, such as `SSS High`, and see each change before you save it.
- Add ReShade presets, select one and remove the files again.
- Update GAMMA and its mods, and keep your own settings and mods.
- Each save makes a backup of both settings files first.

GAMMA GUI is a free fan project. It is not an official product of GSC Game World, which owns S.T.A.L.K.E.R., or of the GAMMA team.

## Install

You need these packages. The names are from Arch Linux:

```bash
sudo pacman -S --needed python uv just git gcc pkgconf gtk4 libadwaita gobject-introspection-runtime luajit bubblewrap 7zip
```

Python must be version 3.14 or later. Then run these commands:

```bash
git clone https://github.com/abnertu/gamma-gui.git
cd gamma-gui
just install
```

They install the app for your user, with an entry in the application menu. For a new version, run `git pull` and `just install` in the same folder.

To remove the app, run `just uninstall`. Your settings, presets and backups stay. If you added ReShade files, remove them on the ReShade page first.

## Use the window

1. Close the game. Mod Organizer 2 can stay open.
2. Start `GAMMA GUI` from the application menu.
3. Choose the folder of Anomaly and the folder of GAMMA. The app asks for them one time. Without GAMMA, read [Install GAMMA](#install-gamma).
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

### Update GAMMA

The page `GAMMA` updates GAMMA and its mods. It also takes over an install that `gamma-launcher` made.

1. Select `Check for updates`. The check reads about 390 pages of ModDB with a pause of 2 seconds after each one, so it takes about 15 minutes. It changes nothing in the game. `Details` below the progress bar lists each step.
2. Look at the list of changes. For a mod that GAMMA does not have any more, you can select `Keep`. The app remembers it, and `Stop keeping` takes it back.
3. Close the game and Mod Organizer 2.
4. Select `Download and update`.

The app builds only the mod folders that changed. These files stay yours:

- A setting that you changed keeps your value. The other settings get the new values of GAMMA.
- Your own mods stay, and so do the order and the switches of your mod list.
- `ReShade.ini` stays as it is.
- A file of GAMMA that you changed goes to `gamma-gui-backup` in the folder of GAMMA or Anomaly, if the update replaces it. So does a file whose origin the app cannot tell. The app never deletes this folder.

If an update stops, select `Finish the update` before you play.

ModDB can refuse a page to the app. The app does not pass a bot check. After too many requests, it stops, shows when you can check again if ModDB names a time, and begins the next check with the rest. It keeps the present file of that mod and names the page. The page of the app shows the reason for each mod. If such a page has a new version, download it in the browser and choose the file in the app. If a mod has no file at all, download it in the browser too. The app finds it in your download folder. You can also skip the mod.

### Install GAMMA

1. Select `Install GAMMA into new folders…` on the page that asks for the folders.
2. Choose two empty folders and a folder for the downloads. The install needs about 180 GB.
3. Select `Install`.
4. Follow the steps on the page. They add Mod Organizer 2 to Steam and install the Windows components. The app already set the folder of the game in Mod Organizer 2.

The steps need `protontricks`, `winetricks` and a running Steam. They come from the [guide of v1ld](https://gist.github.com/v1ld/e9069af307bd90495e0b345f3a260725). The app does not support Steam as a Flatpak. Steam adds the entry itself. When all steps are done, the page shows them as one closed row.

`Name and pictures` gives the entry a name, an icon and pictures, from the app or from your files. The app writes them only after you exit Steam, and only for this entry. The old files go to `~/.local/state/gamma-gui/steam/`. To put them back by hand, exit Steam and copy them to the folders that `where.txt` names.

### Move to another computer

1. On the old computer, select `Export all settings…` in the menu of the title bar. The app writes one ZIP file.
2. On the new computer, [install GAMMA](#install-gamma).
3. Select `Import all settings…`. The app lists each change before it writes.

The file holds the settings, the key bindings, your presets and your ReShade files. It does not hold saved games. The settings of the screen, the graphics card and the sound device stay as they are, unless you turn on their switch.

### Start the game directly

`Launch options` in the steps of Steam sets how Steam starts the entry. Both switches are off at first:

- `Start the game directly` skips the window of Mod Organizer 2. Mod Organizer 2 still runs and gives the mods to the game. Turn the switch off again to manage the mods.
- `Open the game in gamescope` puts the game into [gamescope](https://github.com/ValveSoftware/gamescope), which you install yourself. Use the same size in the video settings of the game. The option `-m 1` keeps the small windows of the start sharp. Remove it from the text if gamescope has to enlarge a game with a lower resolution.

You can also edit the full text. The app writes it only after you exit Steam, and keeps the old file as for the pictures.

## Use the command line

`just install` puts `gamma-gui` in `~/.local/bin`. The commands use the folders that you chose in the window:

```bash
gamma-gui status
gamma-gui get user:r__framelimit
gamma-gui set user:r__framelimit 100
gamma-gui preset show "SSS High"
gamma-gui update --check
gamma-gui verify
gamma-gui steam status
gamma-gui steam look --defaults
gamma-gui steam launch --direct --gamescope 1920x1080
```

Read [the commands](docs/reference/commands.md) for all of them.

## Files

The app keeps its own files in these folders. A set `XDG_CONFIG_HOME`, `XDG_STATE_HOME`, `XDG_DATA_HOME` or `XDG_CACHE_HOME` changes the first part.

| Folder | Content |
|---|---|
| `~/.config/gamma-gui` | [configuration](docs/reference/configuration.md) and your presets |
| `~/.local/state/gamma-gui` | backups, the records of each install and of the added ReShade files, and the files that a reinstall replaced (`reshade/replaced`) |
| `~/.local/share/gamma-gui` | ReShade files that you imported or edited |
| `~/.cache/gamma-gui` | menus of the mods, read again when it is missing |

An update keeps its downloads in the cache folder of `gamma-launcher`, which `gamma/downloads` names.

The app also puts the file `gamma-gui.id` in `anomaly/appdata`. With it, the app finds the backups and the ReShade files again after you move the game folder.

The [built-in presets](docs/reference/presets.md) are a part of the app.

## Security

The menus of the mods are Lua scripts. The app runs them to read the options, inside a `bubblewrap` sandbox.

## License

GAMMA GUI has the [GNU General Public License, version 3](LICENSE). The engine for updates follows the rules of [gamma-launcher](https://github.com/Mord3rca/gamma-launcher) by Mord3rca, which has the same license.

Some files come from other projects and keep their own licenses:

- The [ReShade files](src/gamma_gui/reshade/README.md) have the MIT license or CC0.
- The [icon](data/README.md) and the [pictures for Steam](src/gamma_gui/art/README.md) have the GNU Affero General Public License, version 3.
