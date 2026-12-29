PYTHON ?= python3
VENV ?= .venv
PY := $(VENV)/bin/python
GBC := $(VENV)/bin/blood-gbc

.PHONY: setup examples hello glow counter test test-all lint art

setup:
	$(PYTHON) tools/bootstrap.py
	@if command -v uv >/dev/null 2>&1; then \
		test -x $(PY) || uv venv --python $(PYTHON) $(VENV); \
		uv pip install --python $(PY) -e ".[test]"; \
	else \
		test -x $(PY) || $(PYTHON) -m venv $(VENV); \
		$(PY) -m pip install -e ".[test]"; \
	fi
	$(GBC) doctor

examples: hello glow counter

hello:
	$(GBC) build examples/hello -o build/hello.gbc --title "HELLO BLOOD"

glow:
	$(GBC) build examples/glow -o build/glow.gbc --title "WISP LAKE"

counter:
	$(GBC) build examples/counter --mbc5 -o build/counter.gbc --title COUNTER

art:
	$(GBC) art examples/glow/art.tiles --namespace glow.art

lint:
	$(PY) -m ruff check blood_gbc tests tools
	$(PY) -m ruff format --check blood_gbc tests tools
	$(GBC) art examples/glow/art.tiles --namespace glow.art --check

test:
	$(PY) -m pytest -q

test-all: lint
	$(PY) tests/libretro.py
	$(PY) -m pytest -q
