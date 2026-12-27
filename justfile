@a_default:
    just --list

@lint:
    uv run --project backend ruff check . --fix

@format: 
    uv run --project backend ruff format .

[windows]
[script('powershell.exe', '-NoProfile', '-ExecutionPolicy', 'RemoteSigned', '-File')]
@start:
    docker compose up -d
    exit $LASTEXITCODE

[unix]
@start:
    docker compose up -d

alias start-ai := start

[windows]
[script('powershell.exe', '-NoProfile', '-ExecutionPolicy', 'RemoteSigned', '-File')]
@build:
    docker compose build backend frontend receipt-dispatcher worker llm-worker
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    docker compose up -d --no-build --no-recreate --wait postgres redis minio ollama
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    docker compose up -d --no-deps --no-build --no-recreate minio-init ollama-init
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    docker compose wait minio-init
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    docker compose wait ollama-init
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    docker compose up -d --no-deps --no-build --wait backend
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    docker compose up -d --no-deps --no-build --wait frontend receipt-dispatcher worker llm-worker
    exit $LASTEXITCODE

[unix]
@build:
    docker compose build backend frontend receipt-dispatcher worker llm-worker
    docker compose up -d --no-build --no-recreate --wait postgres redis minio ollama
    docker compose up -d --no-deps --no-build --no-recreate minio-init ollama-init
    docker compose wait minio-init
    docker compose wait ollama-init
    docker compose up -d --no-deps --no-build --wait backend
    docker compose up -d --no-deps --no-build --wait frontend receipt-dispatcher worker llm-worker

[working-directory: 'backend']
@migration_revision message:
    uv run alembic revision -m "{{message}}"

[working-directory: 'backend']
@migration_upgrade:
    uv run alembic upgrade head

[working-directory: 'backend']
@migration_autorevision message:
    uv run alembic revision --autogenerate -m "{{message}}"
