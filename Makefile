.PHONY: install lint format typecheck test test-unit test-integration eval web run deploy-cli deploy-sdk tf-validate clean

install:
	uv sync --extra dev --extra otel

lint:
	uv run ruff check ngo_supply_agent deploy tests
	uv run ruff format --check ngo_supply_agent deploy tests

format:
	uv run ruff format ngo_supply_agent deploy tests
	uv run ruff check --fix ngo_supply_agent deploy tests

typecheck:
	uv run mypy ngo_supply_agent deploy

test:
	uv run pytest --cov=ngo_supply_agent --cov-report=term-missing

test-unit:
	uv run pytest -m unit

test-integration:
	uv run pytest -m integration

eval:
	uv run adk eval ngo_supply_agent evals/ngo_sourcing.evalset.json --config_file_path evals/eval_config.json

web:
	NGO_DATA_BACKEND=mock uv run adk web .

run:
	NGO_DATA_BACKEND=mock uv run adk run ngo_supply_agent

deploy-cli:
	uv run adk deploy agent_engine ngo_supply_agent \
		--project $${GOOGLE_CLOUD_PROJECT:?GOOGLE_CLOUD_PROJECT is required} \
		--region $${GOOGLE_CLOUD_LOCATION:-us-central1} \
		--agent_engine_config_file .agent_engine_config.json \
		--otel_to_cloud \
		--update_if_exists

deploy-sdk:
	uv run python -m deploy.agent_runtime deploy

tf-validate:
	cd infra/terraform && terraform fmt -check -recursive && terraform init -backend=false && terraform validate

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov .coverage dist build
