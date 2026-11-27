# Shortcuts for Linux and macOS. Each one runs `python3 scripts/dev.py <name>`,
# which also works on Windows (see that file for what each command does).
COMMANDS := setup check lint test run replay replay-quick smoke

$(COMMANDS):
	python3 scripts/dev.py $@

.PHONY: $(COMMANDS)
