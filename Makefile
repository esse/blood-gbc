PYTHON ?= python3
VENV ?= .venv
PY := $(VENV)/bin/python
GBC := $(VENV)/bin/blood-gbc

.PHONY: setup setup-native examples hello glow counter orbits harbor sky-relay crosswind test test-all lint art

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

setup-native:
	$(PYTHON) tools/bootstrap_native.py

examples: hello glow counter orbits harbor sky-relay

hello:
	$(GBC) build examples/hello -o build/hello.gbc --title "HELLO BLOOD"

glow:
	$(GBC) build examples/glow -o build/glow.gbc --title "WISP LAKE"

counter:
	$(GBC) build examples/counter --mbc5 -o build/counter.gbc --title COUNTER

orbits:
	$(GBC) build examples/orbits -o build/orbits.gbc --title "ORBIT DESK"

harbor:
	$(GBC) build samples/harbor/project.gbsproj --mbc5 --strict -o build/harbor.gbc --title "KITE HARBOR"

sky-relay:
	$(GBC) build samples/sky-relay/project.gbsproj --mbc5 --strict -o build/sky-relay.gbc --title "SKY RELAY"

crosswind: setup-native
	$(PY) samples/crosswind/prepare.py --build build/crosswind.gbc

art:
	$(GBC) art examples/glow/art.tiles --namespace glow.art
	$(GBC) art examples/orbits/objects.tiles --namespace orbits.objects
	$(GBC) art examples/orbits/sky.png --namespace orbits.sky

lint:
	$(PY) -m ruff check blood_gbc tests tools samples/crosswind
	$(PY) -m ruff format --check blood_gbc tests tools samples/crosswind
	$(GBC) art examples/glow/art.tiles --namespace glow.art --check
	$(GBC) art examples/orbits/objects.tiles --namespace orbits.objects --check
	$(GBC) art examples/orbits/sky.png --namespace orbits.sky --check

test:
	$(PY) -m pytest -q

test-all: lint setup-native
	$(PY) tests/libretro.py
	$(PY) -m pytest -q
