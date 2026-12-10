.PHONY: setup test test-unit lint demo demo-scenarios demo-reset eval report

setup:
	uv sync --locked --group commerce --group commerce-api --group commerce-bedrock --group commerce-policy --group commerce-mcp --group dev
	npm --prefix frontend ci

test:
	@test -n "$$COMMERCE_TEST_DATABASE_URL" || { echo "Set COMMERCE_TEST_DATABASE_URL to a disposable PostgreSQL database."; exit 2; }
	uv run --locked --group commerce --group commerce-api --group commerce-bedrock --group commerce-policy python -m pytest -q

test-unit:
	env -u COMMERCE_TEST_DATABASE_URL uv run --locked --group commerce --group commerce-api --group commerce-bedrock --group commerce-policy python -m pytest -q

lint:
	uv run --locked python scripts/audit_imports.py
	uv run --locked --group commerce python scripts/export_workflow_diagram.py --check
	uv run --locked ruff check .
	uv run --locked ruff format --check .
	uv run --locked mypy --follow-imports=skip decisionops/chat/actions.py decisionops/agents/contracts.py decisionops/domain/eligibility.py decisionops/store/database.py decisionops/llm/session_contract.py
	npm --prefix frontend run build

demo:
	bash scripts/demo.sh start

demo-scenarios:
	bash scripts/demo.sh scenarios

demo-reset:
	COMMERCE_DEMO_PROJECT="$${COMMERCE_DEMO_PROJECT:-decisionops}" COMMERCE_DEMO_RESET="$${COMMERCE_DEMO_PROJECT:-decisionops}" bash scripts/demo.sh reset

eval:
	uv run --locked --group commerce python -m pytest -q -k 'workflow_registry or adaptive_evidence'

report:
	uv run --locked --all-groups python -m evals.report
	uv run --locked --all-groups python scripts/cv_line.py

.PHONY: infra-plan infra-apply infra-destroy
TERRAFORM ?= terraform
INFRA_DIR := infra/terraform

infra-plan:
	$(TERRAFORM) -chdir=$(INFRA_DIR) init
	$(TERRAFORM) -chdir=$(INFRA_DIR) plan -out=decisionops.tfplan

# Operator only. Apply the saved plan after reviewing it.
infra-apply:
	$(TERRAFORM) -chdir=$(INFRA_DIR) apply decisionops.tfplan

# Operator only. Terraform prompts after showing the destroy plan.
infra-destroy:
	$(TERRAFORM) -chdir=$(INFRA_DIR) destroy
