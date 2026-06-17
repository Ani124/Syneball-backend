PYTHON ?= python3
VENV ?= .venv
PIP := $(VENV)/bin/pip
PY := $(VENV)/bin/python
GUNICORN := $(VENV)/bin/gunicorn

.PHONY: setup run dev prod check clean

setup:
	$(PYTHON) -m venv $(VENV)
	$(PIP) install -r requirements.txt

run:
	$(PY) app.py

dev: run

prod:
	$(GUNICORN) --worker-class gthread --threads 8 --bind 0.0.0.0:$${PORT:-5000} app:app

check:
	$(PY) -m py_compile app.py apps/server/app.py

clean:
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
	find . -type f -name '*.pyc' -delete
