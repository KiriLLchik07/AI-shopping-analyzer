@a_default:
    just --list

@lint:
    uv run --project backend ruff check . --fix

@format: 
    uv run --project backend ruff format .

@start:
    docker compose up -d

[windows]
[script('powershell.exe', '-NoProfile', '-ExecutionPolicy', 'RemoteSigned', '-File')]
@start-ai:
    & .\infra\start-local.ps1
    exit $LASTEXITCODE

@build:
    docker compose up -d --build

[working-directory: 'backend']
@migration_revision message:
    uv run alembic revision -m "{{message}}"

[working-directory: 'backend']
@migration_upgrade:
    uv run alembic upgrade head

[working-directory: 'backend']
@migration_autorevision message:
    uv run alembic revision --autogenerate -m "{{message}}"
