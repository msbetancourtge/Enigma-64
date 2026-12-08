# ==============================================================================
# Makefile General — Sistema de Procesamiento del Lenguaje (SPL) Enigma-64
# Responsabilidad: Integrante 7 (Driver Principal, Pipeline & Pruebas)
# ==============================================================================

PYTHON ?= python
CC ?= gcc
CFLAGS ?= -Wall -Wextra -std=c11 -O2

C_DIR = spl/compilador
C_TARGET = $(C_DIR)/test_tablas.exe

.PHONY: all pipeline programa1 programa2 programa3 programa4 programa5 test test-spl test-c clean

all: test-c pipeline

# Los 5 programas del Taller 02 por las 4 etapas (preprocesador -> compilador -> ensamblador
# -> enlazador-cargador) y la CPU de Enigma-64
pipeline:
	$(PYTHON) -m spl

programa1 programa2 programa3 programa4 programa5:
	$(PYTHON) -m spl --taller02 $(subst programa,,$@)

test:
	$(PYTHON) -m pytest -q

test-spl:
	$(PYTHON) -m pytest tests/test_spl -q

test-c:
	$(PYTHON) -m spl --verificar-c

clean:
	-$(MAKE) -C $(C_DIR) clean
	$(PYTHON) -c "import pathlib, shutil; [shutil.rmtree(p, ignore_errors=True) for p in pathlib.Path('.').rglob('__pycache__')]"

