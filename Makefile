.PHONY: install seed serve demo test lint clean

install:
	python -m pip install -e ".[dev]"

seed:
	tracelens demo seed

serve:
	tracelens serve --port 8000

demo: seed
	tracelens serve --port 8000

test:
	python -m pytest -q

lint:
	ruff check .

clean:
	rm -rf data/*.db data/*.db-wal data/*.db-shm .pytest_cache .ruff_cache
	find . -name __pycache__ -type d -prune -exec rm -rf {} +