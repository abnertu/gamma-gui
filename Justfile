set shell := ["bash", "-euo", "pipefail", "-c"]

id := "io.github.abnertu.GammaGui"
share := env("XDG_DATA_HOME", home_directory() / ".local/share")

# List the available recipes.
default:
    @just --list

# Create the environment. GTK 4 and libadwaita must be installed on the system.
setup:
    uv sync --locked

# Check every tracked file. This changes no file.
check:
    just --fmt --check --unstable
    uv run --locked ruff format --check .
    uv run --locked ruff check .
    uv run --locked python scripts/blank-lines.py src tests scripts
    uv run --locked mypy
    stylua --check src
    luacheck --quiet src
    uv run --locked taplo fmt --check $(git ls-files '*.toml')
    uv run --locked taplo lint $(git ls-files '*.toml')
    desktop-file-validate data/{{ id }}.desktop
    uv run --locked rumdl check .
    uv run --locked rumdl fmt --check .
    uv run --locked python scripts/reference.py --check
    uv run --locked pytest -q
    git diff --check HEAD

# Format every tracked file.
fmt:
    just --fmt --unstable
    uv run --locked python scripts/blank-lines.py --fix src tests scripts/make-lut.py scripts/reference.py
    uv run --locked ruff check --fix .
    uv run --locked ruff format .
    stylua src
    uv run --locked taplo fmt $(git ls-files '*.toml')
    uv run --locked rumdl fmt .

# Write docs/reference/ from the code.
reference:
    uv run --locked python scripts/reference.py

# Start the app from the source tree.
run *args:
    uv run --locked gamma-gui {{ args }}

# Install the app for this user, with an entry in the application menu.
install:
    uv tool install --reinstall-package gamma-gui .
    install -Dm644 data/{{ id }}.png "{{ share }}/icons/hicolor/256x256/apps/{{ id }}.png"
    # A desktop session can have no ~/.local/bin in its PATH, so the entry names the full path.
    sed "s|^Exec=.*|Exec=\"$(uv tool dir --bin)/gamma-gui\"|" data/{{ id }}.desktop \
        | install -Dm644 /dev/stdin "{{ share }}/applications/{{ id }}.desktop"

# Remove what `just install` added. The settings, presets and backups stay.
uninstall:
    uv tool uninstall gamma-gui
    rm -f "{{ share }}/icons/hicolor/256x256/apps/{{ id }}.png" "{{ share }}/applications/{{ id }}.desktop"
