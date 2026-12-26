set shell := ["bash", "-euo", "pipefail", "-c"]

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
    uv run --locked python scripts/blank-lines.py src
    uv run --locked mypy
    uv run --locked taplo fmt --check pyproject.toml
    uv run --locked rumdl check .
    git diff --check HEAD

# Format every tracked file.
fmt:
    just --fmt --unstable
    uv run --locked python scripts/blank-lines.py --fix src
    uv run --locked ruff check --fix .
    uv run --locked ruff format .
    uv run --locked taplo fmt pyproject.toml
    uv run --locked rumdl fmt .

# Start the app from the source tree.
run *args:
    uv run --locked gamma-gui {{ args }}
