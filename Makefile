.PHONY: up down logs test lint format migrate

up:
	docker compose up --build

down:
	docker compose down

logs:
	docker compose logs -f

test:
	pytest

lint:
	ruff check .

format:
	ruff format .

migrate:
	alembic upgrade head
