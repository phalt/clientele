help:
	@echo Developer commands for Clientele
	@echo
	@grep -E '^[ .a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-20s\033[0m %s\n", $$1, $$2}'
	@echo

install:  ## Install requirements ready for development
	uv sync

deploy-docs:  ## Build and deploy the documentation
	uv run zensical build --clean --strict
	uv run ghp-import --no-jekyll --push --force --message "Deploy docs" site

docs-serve:  ## Run a local documentation server
	uv run zensical serve

release:  ## Build a new version and release it
	uv build
	uv publish

ty: ## Run a static syntax check
	uv run ty check .

lint-imports: ## Check the import contracts in pyproject.toml
	uv run lint-imports

format: ## Format the code correctly
	uv run ruff format .
	uv run ruff check --fix .

clean:  ## Clear any cache files and test files
	rm -rf .ty_cache
	rm -rf .pytest_cache
	rm -rf .ruff_cache
	rm -rf .import_linter_cache
	rm -rf test_output
	rm -rf site/
	rm -rf dist/
	rm -rf **/__pycache__
	rm -rf **/*.pyc
	rm -rf htmlcov/
	rm -rf .coverage

test:  ## Run tests
	uv run pytest -vvv -x --cov=clientele --cov-report=term-missing --cov-report=html --cov-config=pyproject.toml

test-requests-urllib3:  ## Run the requests backend tests with the real urllib3, not niquests' replacement
	uv run --isolated --no-project --with-editable . --with requests --with responses --with pytest --with pytest-asyncio --with pytest-httpserver --with pytest-httpx2 \
		pytest tests/http/backends/test_requests_backend.py

test-e2e:  ## Run the end-to-end tests, and build and install the wheel
	uv run pytest tests/e2e -m "install or not install"

SERVER ?= https://api.clientele.dev
test-docs:  ## Run the examples in the README and the docs
	uv run python .claude/skills/verify-docs/scripts/check_docs.py --server $(SERVER)

shell:  ## Run an ipython shell
	uv run ipython

# clientele_api.json is a copy of https://api.clientele.dev/openapi.json
generate-test-clients:  ## regenerate the test clients in the tests/ directory
	uv sync
	uv run clientele start-api -f example_openapi_specs/best.json -o tests/api_clients/test_client/ --regen
	uv run clientele start-api -o tests/api_clients/test_basic_client/ --regen
	uv run clientele start-api -f example_openapi_specs/best.json -o tests/api_clients/async_test_client/ --asyncio --regen
	uv run clientele start-api -f example_openapi_specs/clientele_api.json -o tests/api_clients/clientele_api_client/ --regen
	uv run clientele start-api -f server_examples/fastapi/openapi.json -o server_examples/fastapi/client/ --regen
	uv run clientele start-api -f server_examples/django_rest_framework/openapi.yaml -o server_examples/django_rest_framework/client/ --regen
	uv run clientele start-api -f server_examples/django_ninja/openapi.json -o server_examples/django_ninja/client/ --regen

open-coverage-report:  ## Open the coverage report in a browser
	uv run python3 -m webbrowser file://$(PWD)/htmlcov/index.html
