.DEFAULT_GOAL := ci

.PHONY: ci lock format lint typecheck test coverage frontend-coverage frontend-quality frontend-test frontend-security security build smoke artifact-check

ci: lock format lint typecheck test coverage frontend-quality security build smoke artifact-check

lock:
	uv lock --check

format:
	uv run black --check .

lint:
	uv run ruff check .

typecheck:
	uv run mypy --strict src tests scripts

test:
	uv run coverage erase
	uv run coverage run -m pytest

coverage:
	uv run coverage xml
	uv run python scripts/check_package_coverage.py coverage.xml --minimum 98
	uv run coverage report

frontend-coverage:
	node scripts/check_frontend_coverage.mjs coverage/coverage-final.json 98

frontend-quality:
	npm ci
	npm run format:check
	npm run lint
	npm run typecheck
	npm test
	$(MAKE) frontend-coverage
	npm audit --audit-level=moderate

frontend-test:
	npm ci
	npm test
	$(MAKE) frontend-coverage

frontend-security:
	npm ci
	npm audit --audit-level=moderate

security:
	uv run pip-audit

build:
	rm -rf dist
	uv build

smoke: build
	uv run python scripts/smoke_install.py dist/*.whl dist/*.tar.gz

artifact-check:
	uv run python scripts/check_artifacts.py
