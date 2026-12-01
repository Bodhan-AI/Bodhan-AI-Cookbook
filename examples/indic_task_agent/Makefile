.PHONY: setup test lint check server inspector demo-inputs eval demo-runs docker clean

# Python 3.11+, preferring 3.12 (what the test suite runs on); override with `make setup PYTHON=/path/to/python3`.
PYTHON ?= $(shell for p in python3.12 python3.13 python3.11 python3; do command -v $$p >/dev/null 2>&1 && echo $$p && break; done)
VENV ?= .venv
BIN := $(VENV)/bin

# One-command setup from a clean clone: venv + pinned deps + this package (editable).
setup:
	$(PYTHON) -m venv $(VENV)
	$(BIN)/pip install -q --upgrade pip
	$(BIN)/pip install -q -r requirements-dev.txt
	@[ -f .env ] || cp .env.example .env
	@echo "Ready. Fill in .env, then: source $(VENV)/bin/activate"

test:
	$(BIN)/pytest -q

lint:
	$(BIN)/ruff check src tests scripts
	$(BIN)/ruff format --check src tests scripts

check: lint test

# The MCP server on its own, over stdio.
server:
	$(BIN)/python -m bodhan_mcp

# Explore the tools interactively in the official MCP Inspector (needs Node.js).
inspector:
	npx -y @modelcontextprotocol/inspector $(BIN)/python -m bodhan_mcp

# Generate the demo inputs with Bodhan models + Pillow rendering (under ₹3).
demo-inputs:
	$(BIN)/python scripts/make_demo_inputs.py --out sample_data

# Run the self-evaluation suite and print a pass rate.
eval:
	$(BIN)/python -m bodhan_agent.eval --suite evals/tasks.toml --out eval_runs

# The same, then copy each run's result.md, report.json and trace.jsonl to demo_runs/ for the pull request
# (text only, with this machine's paths made relative).
demo-runs:
	$(BIN)/python -m bodhan_agent.eval --suite evals/tasks.toml --out eval_runs --export demo_runs

docker:
	docker build -t indic-task-agent .

clean:
	rm -rf out out_replay eval_runs bodhan_outputs .pytest_cache .ruff_cache
