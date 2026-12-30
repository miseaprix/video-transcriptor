.PHONY: install dev dev-backend dev-frontend run build test lint docker-up docker-gpu docker-down logs clean deploy deploy-watch deploy-cpu deploy-gpu deploy-start deploy-stop deploy-status deploy-logs deploy-enable deploy-disable

PYTHON := .venv/bin/python
UV_CACHE_DIR := $(CURDIR)/.uv-cache

install:
	UV_CACHE_DIR=$(UV_CACHE_DIR) uv venv --python 3.12 .venv
	UV_CACHE_DIR=$(UV_CACHE_DIR) uv pip install --python $(PYTHON) -r backend/requirements-dev.txt
	$(PYTHON) backend/app/services/voice_models.py data/voice-models
	cd frontend && npm ci --no-audit --no-fund

dev:
	./scripts/dev.sh

dev-backend:
	PYTHONPATH=backend $(PYTHON) -m uvicorn app.main:app --reload --port 8000

dev-frontend:
	npm run dev --prefix frontend

build:
	npm run build --prefix frontend

run: build
	PYTHONPATH=backend $(PYTHON) -m uvicorn app.main:app --host 0.0.0.0 --port 8000

test:
	$(PYTHON) -m pytest -q
	npm run typecheck --prefix frontend
	npm test --prefix frontend

lint:
	$(PYTHON) -m ruff check backend/app backend/tests
	npm run typecheck --prefix frontend

# Déploiement : natif sur Mac Apple Silicon (GPU Apple), Docker ailleurs.
deploy:
	./scripts/deploy.sh

deploy-watch:
	./scripts/deploy.sh --watch

deploy-cpu:
	./scripts/deploy.sh --cpu

deploy-gpu:
	./scripts/deploy.sh --gpu

deploy-start:
	./scripts/deploy.sh start

deploy-stop:
	./scripts/deploy.sh stop

deploy-status:
	./scripts/deploy.sh status

deploy-logs:
	./scripts/deploy.sh logs

deploy-enable:
	./scripts/deploy.sh enable

deploy-disable:
	./scripts/deploy.sh disable

docker-up:
	docker compose up -d --build

docker-gpu:
	docker compose -f docker-compose.yml -f docker-compose.gpu.yml up -d --build

docker-down:
	docker compose down

logs:
	docker compose logs -f --tail=100

clean:
	rm -rf frontend/dist .pytest_cache .ruff_cache
