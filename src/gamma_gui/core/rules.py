"""What the scripts of the game do with some options. The menus do not declare these facts."""

from collections.abc import Callable
from dataclasses import dataclass


def _same(value: float) -> float:
    return value


def _inverse(value: float) -> float:
    return 1 / value if value else value


def _shadow_minimum(value: float) -> float:
    sizes: dict[float, float] = {0: 128, 1: 256, 2: 512, 4: 1536}

    return sizes.get(value, 768)


def _shadow_maximum(value: float) -> float:
    sizes: dict[float, float] = {1: 2048, 2: 2560, 3: 3072, 4: 4096}

    return sizes.get(value, 1536)


@dataclass(frozen=True)
class ConsoleLink:
    """A console value that a shader script computes from a mod option.

    The script does this when a game loads. The engine needs some of the values earlier, at its start.
    """

    command: str
    # The position in a value such as ``(1.0, 2.0)``. None is a command with one number.
    position: int | None = None
    convert: Callable[[float], float] = _same

    def update(self, current: str, number: float) -> str:
        """Return the console value for a new number of the option. The other positions stay."""
        value = self.convert(number)

        if self.position is None:
            return f"{value:.10g}"

        parts = [part.strip() for part in current.strip("()").split(",")]
        parts[self.position] = f"{value:.6f}"

        return f"({', '.join(parts)})"


# From the ssfx_*.script files of Screen Space Shaders 24, by Ascii1457.
CONSOLE_LINKS = {
    "ssfx_module/ao/quality_mcm": ConsoleLink("ssfx_ao_quality"),
    "ssfx_module/ao/res_mcm": ConsoleLink("ssfx_ao", 0, _inverse),
    "ssfx_module/il/quality_mcm": ConsoleLink("ssfx_il_quality"),
    "ssfx_module/il/res_mcm": ConsoleLink("ssfx_il", 0, _inverse),
    "ssfx_module/inter_grass/max_entities_mcm": ConsoleLink("ssfx_grass_interactive", 1),
    "ssfx_module/parallax/refine_mcm": ConsoleLink("ssfx_pom_refine"),
    "ssfx_module/shadows/lod_max_mcm": ConsoleLink("ssfx_shadows", 1, _shadow_maximum),
    "ssfx_module/shadows/lod_min_mcm": ConsoleLink("ssfx_shadows", 0, _shadow_minimum),
    "ssfx_module/shw_cascades/resolution_1_mcm": ConsoleLink("ssfx_cascades_resolution", 0),
    "ssfx_module/shw_cascades/resolution_2_mcm": ConsoleLink("ssfx_cascades_resolution", 1),
    "ssfx_module/shw_cascades/resolution_3_mcm": ConsoleLink("ssfx_cascades_resolution", 2),
    "ssfx_module/ssfx_rain_module/ssfx_rain_main/quality_mcm": ConsoleLink("ssfx_rain_1", 3),
    "ssfx_module/ssr/quality_mcm": ConsoleLink("ssfx_ssr_quality"),
    "ssfx_module/ssr/render_scale_mcm": ConsoleLink("ssfx_ssr", 0, _inverse),
    "ssfx_module/sss/quality_dir_mcm": ConsoleLink("ssfx_sss_quality", 0),
    "ssfx_module/sss/quality_point_mcm": ConsoleLink("ssfx_sss_quality", 1),
    "ssfx_module/terrain/pom_refine_mcm": ConsoleLink("ssfx_terrain_pom_refine"),
    "ssfx_module/water/parallax_quality_mcm": ConsoleLink("ssfx_water_quality", 1),
    "ssfx_module/water/ssr_quality_mcm": ConsoleLink("ssfx_water_quality", 0),
    "ssfx_module/water/ssr_res_mcm": ConsoleLink("ssfx_water", 0, _inverse),
}


@dataclass(frozen=True)
class ConsoleOption:
    """A number of the console that no menu of the game shows, with the limits of the engine."""

    command: str
    # The built-in option that it follows on the page.
    after: str
    # In English in each language, like the labels of the game around it.
    label: str
    hint: str
    default: float
    minimum: float
    maximum: float
    step: float


# From xr_ioc_cmd.cpp and ActorInput.cpp of xray-monolith, the engine of the modded executables.
CONSOLE_OPTIONS = [
    ConsoleOption(
        "mouse_sens_vertical",
        "control/general/mouse_sens",
        "Vertical Sensitivity",
        "How fast the view turns up and down. With 1, it turns at 75% of the speed to the sides. With 1.33, both speeds are equal.",
        default=1,
        minimum=0.1,
        maximum=3,
        step=0.01,
    )
]

# Built-in options whose code only sends a console command: the command, and its value for each choice.
CONSOLE_CHOICES = {
    "video/basic/screen_mode": ("rs_screenmode", {"1": "fullscreen", "2": "borderless", "3": "windowed"})
}

# Built-in options whose code only updates the screen of a running game. Other scripts read the stored value.
STORED_ONLY = {
    "video/hud/autohide_stamina_bar",
    "video/hud/show_minimap",
    "video/hud/show_slots",
}
