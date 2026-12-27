.PHONY: check lint types test fmt install dev run image psql db-reset \
        migrate db-wipe login chats channel index markets book config account user

# Everything CI checks
check: lint types test

# Formatting and lint rules
lint:
	uv run ruff format --check .
	uv run ruff check .

# Types, strict
types:
	uv run mypy

# Tests
test:
	uv run pytest

# Format, and fix what lints
fmt:
	uv run ruff format .
	uv run ruff check --fix .

# Install the locked dependencies
install:
	uv sync --locked

# The whole dev stack, through process-compose
dev: install
	process-compose up

# The service alone
run:
	uv run python -m autobet run

# Build the production image
image:
	docker build --tag autobet:local .

# A shell on the dev database, as the app's role
psql:
	docker compose exec postgres psql -U autobet

# Delete the dev database; the next `make dev` starts a new one
db-reset:
	docker compose down --volumes

# Apply pending migrations
migrate:
	uv run python -m autobet migrate

# Empty the schema, keeping the server
db-wipe:
	docker compose exec postgres psql -U autobet -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"

# Interactive auth; writes data/telethon.session
login:
	uv run python -m autobet login

# Every chat id this session can see
chats:
	uv run python -m autobet chats

# Watched chats; ARGS="enable <chat_id>"
channel:
	uv run python -m autobet channel $(ARGS)

# Walk the board into the events table
index:
	uv run python -m autobet index

# Add bet types to data/markets.json; needs an index
markets:
	uv run python -m autobet markets

# The book's endpoints; ARGS="<key> <value>", ARGS=--enable
book:
	uv run python -m autobet book $(ARGS)

# Stored settings; ARGS="<key> <value>", --reveal shows secrets
config:
	uv run python -m autobet config $(ARGS)

# Accounts tips are staked through; ARGS="add <email>"
account:
	uv run python -m autobet account $(ARGS)

# Each person's stake and limits; ARGS="<email> <key> <value>"
user:
	uv run python -m autobet user $(ARGS)
