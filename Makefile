VENV ?= .venv
BIN := $(VENV)/bin
BACKEND := backend

.PHONY: soak release web-check web-e2e install lint format typecheck test check schema audit migrations-check deploy-check

install:
	python3 -m venv $(VENV)
	$(BIN)/pip install -r $(BACKEND)/requirements/dev.txt

lint:
	cd $(BACKEND) && ../$(BIN)/ruff check . && ../$(BIN)/ruff format --check .

format:
	cd $(BACKEND) && ../$(BIN)/ruff format . && ../$(BIN)/ruff check . --fix

typecheck:
	cd $(BACKEND) && ../$(BIN)/mypy .

test:
	cd $(BACKEND) && ../$(BIN)/python -m pytest --cov

schema:
	cd $(BACKEND) && ../$(BIN)/python manage.py spectacular --file ../docs/api/openapi.yaml --validate --fail-on-warn

migrations-check:
	cd $(BACKEND) && ../$(BIN)/python manage.py makemigrations --check --dry-run

audit:
	cd $(BACKEND) && ../$(BIN)/bandit -q -r apps config -c pyproject.toml
	cd $(BACKEND) && ../$(BIN)/pip-audit -r requirements/dev.txt --no-deps --disable-pip

# Needs DJANGO_SECRET_KEY (50+ random chars) and ALLOWED_HOSTS exported.
soak:
	cd $(BACKEND) && ../$(BIN)/python -m pytest tests/soak -q --no-cov

release:
	./scripts/build_release.sh dist

deploy-check:
	cd $(BACKEND) && DJANGO_SETTINGS_MODULE=config.settings.prod ../$(BIN)/python manage.py check --deploy

check: lint typecheck migrations-check test audit

web-check:
	cd web && npm ci && npm run check

web-e2e:
	cd web && npm run test:e2e
