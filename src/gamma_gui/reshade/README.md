# ReShade files of the app

The app copies these files to the game. This folder has the layout of `anomaly/bin`.

| File | Origin | License |
|---|---|---|
| `reshade-presets/*.ini`, `ZoneLocalContrast.fx` | this project | GPL-3.0-only |
| `deepzone.png`, `vividzone.png` | `scripts/make-lut.py` of this project | GPL-3.0-only |
| `ArtisticVignette.fx` | [FXShaders](https://github.com/luluco250/FXShaders), commit `76365e35c48e` | [MIT](licenses/ArtisticVignette.txt) |
| `CAS.fx` | [SweetFX](https://github.com/CeeJayDK/SweetFX), commit `2346a526d958`: AMD FidelityFX CAS | MIT, in the file |
| `FilmGrain.fx` | [SweetFX](https://github.com/CeeJayDK/SweetFX), commit `93ddf39b357f` | [MIT](licenses/FilmGrain.txt) |
| `Glamayre_Fast_Effects.fx` | [Glamarye Fast Effects](https://github.com/rj200/Glamarye_Fast_Effects_for_ReShade), commit `9dd9b826fa2c` | [MIT](licenses/Glamayre_Fast_Effects.txt) |
| `SharpContrast.fx` | [Insane Shaders](https://github.com/LordOfLunacy/Insane-Shaders), commit `19397d503e2f` | [CC0-1.0](licenses/SharpContrast.txt) |

The files from other projects have no changes. `SharpContrast.fx` and `FilmGrain.fx` are here because presets of GAMMA need them.

`ZoneLocalContrast.fx` takes the place of `Clarity.fx` by Ioxa, which has no license. It shares no code with it.
