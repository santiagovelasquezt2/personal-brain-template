# Run the whole suite with the Python the engine runs on (macOS /usr/bin/python3 is 3.9).
PYTHON ?= python3

test:
	$(PYTHON) tests/run.py

.PHONY: test
