PYTHON ?= python3

.PHONY: all fetch build reproducibility test audit audit-opencc audit-input-coverage audit-release-consistency audit-stage-shadows audit-stage-overlaps test-coretext test-browser quality compatibility package clean

all: audit-release-consistency audit-stage-shadows audit-stage-overlaps test audit-input-coverage

fetch:
	$(PYTHON) scripts/fetch_sources.py

build: fetch
	$(PYTHON) scripts/build_fonts.py

reproducibility: fetch
	$(PYTHON) scripts/reproducibility_gate.py

test: build
	$(PYTHON) scripts/test_fonts.py

audit: build
	$(PYTHON) scripts/audit_frozen_context.py

audit-opencc: build
	$(PYTHON) scripts/run_opencc_gate.py

audit-input-coverage: build
	$(PYTHON) scripts/audit_input_coverage.py

audit-release-consistency:
	$(PYTHON) scripts/audit_release_consistency.py

audit-stage-shadows:
	$(PYTHON) scripts/audit_stage_shadows.py --fail-on-review

audit-stage-overlaps:
	$(PYTHON) scripts/audit_stage_overlaps.py --fail-on-unclassified-multichar

test-coretext: build
	xcrun swift tests/coretext_check.swift \
		tests/engine_cases.json \
		reports/coretext-report.json
	$(PYTHON) scripts/finalize_engine_report.py \
		--engine CoreText \
		--report reports/coretext-report.json \
		--harness tests/coretext_check.swift \
		--manifest tests/engine_cases.json \
		--reference-font sources/jf-openhuninn-2.1.ttf

test-browser: build
	$(PYTHON) scripts/run_browser_gate.py
	$(PYTHON) scripts/finalize_engine_report.py \
		--engine Chromium \
		--report reports/browser-report.json \
		--harness tests/browser_check.html \
		--manifest tests/engine_cases.json \
		--reference-font sources/jf-openhuninn-2.1.ttf

quality: build
	$(PYTHON) scripts/quality_gate.py

compatibility: build
	$(PYTHON) scripts/verify_manual_compatibility.py

package: audit-release-consistency compatibility
	$(PYTHON) -I scripts/audit_public_repo.py --tree HEAD --require-worktree-match
	$(PYTHON) scripts/audit_input_coverage.py
	$(PYTHON) scripts/package_release.py --tag "$(TAG)"

clean:
	find dist -maxdepth 1 -type f ! -name '.gitkeep' -delete
	find reports -maxdepth 1 -type f \
		! -name '.gitkeep' \
		! -name 'opencc-context-audit.json' \
		! -name 'manual-compatibility-report.json' \
		! -name 'namecheck-report.json' \
		-delete
