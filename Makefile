PYTHON ?= python3

.PHONY: all fetch build reproducibility test audit audit-opencc test-coretext test-browser quality compatibility package clean

all: fetch build test

fetch:
	$(PYTHON) scripts/fetch_sources.py

build:
	$(PYTHON) scripts/build_fonts.py

reproducibility:
	$(PYTHON) scripts/reproducibility_gate.py

test:
	$(PYTHON) scripts/test_fonts.py

audit:
	$(PYTHON) scripts/audit_frozen_context.py

audit-opencc:
	$(PYTHON) scripts/run_opencc_gate.py

test-coretext:
	xcrun swift tests/coretext_check.swift

test-browser:
	$(PYTHON) scripts/run_browser_gate.py
	$(PYTHON) scripts/finalize_engine_report.py \
		--engine Chromium \
		--report reports/browser-report.json \
		--harness tests/browser_check.html

quality:
	$(PYTHON) scripts/quality_gate.py

compatibility:
	$(PYTHON) scripts/verify_manual_compatibility.py

package: compatibility
	$(PYTHON) scripts/package_release.py --tag "$(TAG)"

clean:
	find dist -maxdepth 1 -type f ! -name '.gitkeep' -delete
	find reports -maxdepth 1 -type f \
		! -name '.gitkeep' \
		! -name 'opencc-context-audit.json' \
		! -name 'manual-compatibility-report.json' \
		! -name 'namecheck-report.json' \
		-delete
