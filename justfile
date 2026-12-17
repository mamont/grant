# Always isolate Grant from any parent project's activated environment.
export UV_PROJECT_ENVIRONMENT := justfile_directory() / ".venv"

default:
    @just --list

# Run the CLI from source. Use -C to select another repository.
[positional-arguments]
grant *args:
    @uv run --locked grant "$@"

# Check formatting, lint and run the offline suite.
check:
    uv run --locked ruff format --check src tests
    uv run --locked ruff check src tests
    uv run --locked pytest -q
