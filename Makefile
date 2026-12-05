ifeq ($(OS),Windows_NT)
GIT_EXEC_PATH := $(shell git --exec-path)
SHELL := $(GIT_EXEC_PATH)/../../../bin/bash.exe
BASH := "$(SHELL)"
else
SHELL := bash
BASH := bash
endif

HOOKS_DIR := $(shell git rev-parse --git-path hooks)
# Fall back to the working directory (where make runs, i.e. the repo root) when
# `git rev-parse --show-toplevel` cannot resolve a work tree. In a linked
# worktree whose git context resolves to a git dir rather than a work tree,
# show-toplevel exits 128 and previously expanded to an empty prefix, turning
# the source into `/scripts/dev-harness/_resolve_python.sh: No such file` and
# breaking every target. Use the make process's working directory rather than
# a command substitution: it remains shell data even when the checkout name
# contains quote or command-substitution characters.
# GNU Make supplies a built-in PYTHON=python default. Treat that as unset so
# harness targets still resolve this checkout's backend venv, while retaining
# explicit command-line and environment overrides for callers.
ifeq ($(origin PYTHON),default)
PYTHON := $(shell bash -c 'cd -P "$$PWD"; source "$$PWD/scripts/dev-harness/_resolve_python.sh"; dev_harness_python')
else
PYTHON ?= $(shell bash -c 'cd -P "$$PWD"; source "$$PWD/scripts/dev-harness/_resolve_python.sh"; dev_harness_python')
endif
# Export so recipes use $$PYTHON (shell variable expansion) instead of $(PYTHON)
# (Make text interpolation). Shell variable expansion treats the resolved path
# as data and cannot be broken by quote or command-substitution characters in
# the checkout root, unlike Make interpolation into recipe shell text.
export PYTHON
# Keep the checkout-local interpreter resolution inside Bash so native GNU
# Make never exports a Unicode checkout path through its legacy code page.
PYTHON_RUNNER := $(BASH) scripts/dev-harness/run-python.sh
DESKTOP_USER ?= alice
DESKTOP_APP_NAME ?=
CHAT_FIRST_E2E_ACTION ?= prepare
CHAT_FIRST_E2E_CASE ?= enabled
CHAT_FIRST_E2E_SECONDS ?= 86400

.PHONY: setup setup-main setup-hooks setup-backend lane-backend lane-bootstrap preflight backend-ratchet-preflight runtime-image-source-closure runtime-image-smoke dev-check dev-up dev-status dev-summary dev-reset dev-reset-onboarding dev-down dev-restart dev-stripe-prices dev-logs dev-listen-probe dev-parity mobile-session mobile-verify dev dev-desktop dev-init dev-verify list-memory-scenarios seed-memory-scenario reset-memory-scenario desktop-run-local chat-first-e2e-fixture run-canonical-maintenance

# Baseline setup is deliberately limited to prerequisites that the default
# pre-push gate may require; app and desktop runtime environments stay opt-in.
setup: setup-main setup-hooks setup-backend
	@echo "Worktree setup complete: hooks installed and backend pre-push environment ready."

setup-main:
	@$(BASH) scripts/setup-refresh-main.sh

setup-hooks:
	@$(BASH) scripts/install-git-hooks.sh

setup-backend:
	@$(BASH) backend/scripts/sync-python-deps.sh

# Opt-in wheel install for the mobile harness and pre-push backend gates.
# Not lock-hash identical; use `make setup` / `make setup-backend` for the locked environment.
lane-backend:
	$(BASH) scripts/dev-harness/lane-backend.sh

lane-bootstrap:
	$(BASH) scripts/dev-harness/bootstrap-lane-worktree.sh

preflight:
	$(PYTHON_RUNNER) .github/scripts/pr_preflight.py --lane local --base origin/main

# Offline operator gate: the caller wraps this target in omi-heavy on shared hosts.
.PHONY: batch-replay
batch-replay:
	@test -n "$(REF)" -a -n "$(BASE)" -a -n "$(CORPUS)" -a -n "$(OUTPUT)" || (echo 'Required: REF BASE CORPUS OUTPUT'; exit 2)
	backend/.venv/bin/python -I backend/testing/batch_replay/gate.py --ref "$(REF)" --base "$(BASE)" --corpus "$(CORPUS)" --output "$(OUTPUT)"

# Diagnostic-only workerd comparison. The committed lane 7 gate remains test.sh/jobd.
.PHONY: oracle-diag
ORACLE_DIAG_OUTPUT ?= ../ordinary-sync-diagnostic-$(WORKERD_REF).json
oracle-diag:
	@test -n "$(WORKERD_REF)" || { echo 'Required: WORKERD_REF=<full commit SHA>' >&2; exit 2; }
	cd backend-go && ./scripts/with-postgres.sh ./scripts/with-firestore.sh ./tools/replay/oracle-diag.sh "$(WORKERD_REF)" "$(abspath $(ORACLE_DIAG_OUTPUT))"

# Local stage replay; expected incident stops are successful reproductions.
CASES ?= backend/testing/replay_harness/fixtures/privacy-transitions-smoke

REPLAY_RUNTIME_ARGS = $(if $(RUNTIME_ENV),--runtime-env "$(RUNTIME_ENV)")

REPLAY_DECRYPT_ARGS = $(if $(SECRET_FILE),--secret-file "$(abspath $(SECRET_FILE))") $(if $(UID_FILE),--uid-file "$(abspath $(UID_FILE))") $(if $(CONSENT_FILE),--consent-file "$(abspath $(CONSENT_FILE))")

.PHONY: replay-harness replay-privacy-full
replay-harness:
	@test -n "$(CASES)" -a -n "$(OUTPUT)" || (echo 'Required: CASES OUTPUT'; exit 2)
	cd backend && .venv/bin/python -m testing.replay_harness run $(foreach case,$(CASES),--case "$(abspath $(case))") --output "$(abspath $(OUTPUT))" $(REPLAY_DECRYPT_ARGS) $(REPLAY_RUNTIME_ARGS) $(if $(PRIVACY_TTL_OVERRIDE_S),--privacy-ttl-override-s $(PRIVACY_TTL_OVERRIDE_S))

# Large synthetic privacy qualification stays on the caller's heavy lane.
replay-privacy-full:
	@test -n "$(OUTPUT)" || (echo 'Required: OUTPUT'; exit 2)
	cd backend && .venv/bin/python -m testing.replay_harness.gen_privacy_timeline --transitions 1400 --output "$(abspath $(OUTPUT))/privacy-transitions-full"
	$(MAKE) replay-harness CASES="$(abspath $(OUTPUT))/privacy-transitions-full" OUTPUT="$(abspath $(OUTPUT))/report"

# Fixed adapter against immutable product refs; caller owns the emulator session.
.PHONY: replay-gate
replay-gate:
	@test -n "$(REF)" -a -n "$(BASE)" -a -n "$(CASES)" -a -n "$(OUTPUT)" || (echo 'Required: REF BASE CASES OUTPUT'; exit 2)
	@backend/.venv/bin/python -I backend/testing/replay_harness/gate.py --ref "$(REF)" --base "$(BASE)" $(foreach case,$(CASES),--case "$(abspath $(case))") --output "$(abspath $(OUTPUT))" $(REPLAY_DECRYPT_ARGS) $(REPLAY_RUNTIME_ARGS) $(if $(K),--repeats "$(K)") $(if $(filter 1,$(REGRESSION_ONLY)),--regression-only) $(if $(WORKER_TIMEOUT),--worker-timeout "$(WORKER_TIMEOUT)")

# Backend ratchet guard tests (test_*ratchet*.py plus the reason-label enums)
# through backend/test.sh; included by scripts/pr-preflight --all for backend
# changes so CI-only ratchets surface before the push, not after it.
backend-ratchet-preflight:
	$(BASH) scripts/backend-ratchet-preflight

runtime-image-source-closure:
	$(PYTHON_RUNNER) backend/scripts/runtime_image_contracts.py check

runtime-image-smoke:
	@test -n "$(SERVICE)" || (echo "SERVICE is required (for example: make runtime-image-smoke SERVICE=pusher)" >&2; exit 2)
	$(PYTHON_RUNNER) backend/scripts/runtime_image_contracts.py build-smoke --service "$(SERVICE)" --image "$(or $(IMAGE),omi-$(SERVICE):dev)"

dev-check:
	$(BASH) scripts/dev-harness/dev-check.sh

dev-up:
	$(BASH) scripts/dev-harness/dev-up.sh

dev:
	$(MAKE) dev-up

dev-desktop:
	$(MAKE) dev
	$(MAKE) desktop-run-local

dev-init:
	$(BASH) scripts/dev-harness/dev-init.sh

dev-verify:
	$(BASH) scripts/dev-harness/verify-desktop-local-launch.sh

dev-status:
	$(BASH) scripts/dev-harness/dev-status.sh

dev-summary:
	$(BASH) scripts/dev-harness/dev-summary.sh

dev-reset:
	$(BASH) scripts/dev-harness/dev-reset.sh

# Send one local account through first-run onboarding again. ACCOUNT=<uid> (default: the app's local-dev sign-in).
dev-reset-onboarding:
	$(BASH) scripts/dev-harness/dev-reset-onboarding.sh $(if $(ACCOUNT),--uid $(ACCOUNT),)

dev-down:
	$(BASH) scripts/dev-harness/dev-down.sh

# Read production's plan prices from Stripe into the local price cache (needs OMI_LOCAL_STRIPE_PRICE_READ_KEY).
dev-stripe-prices:
	$(BASH) scripts/dev-harness/dev-stripe-prices.sh

# Restart the application services only; the emulators and Redis keep running, so local data stays.
dev-restart:
	$(BASH) scripts/dev-harness/dev-restart.sh

dev-logs:
	$(BASH) scripts/dev-harness/dev-logs.sh

# Stream the LibriSpeech fixture through the running stack's /v4/listen (ARGS="--codec opus" for the pendant codec;
# ARGS="--finish end" or "--finish silence" then checks the conversation is finished with a title).
dev-listen-probe:
	$(BASH) scripts/dev-harness/listen-probe.sh $(ARGS)

# Prod-parity profile (scripts/dev-harness/PROD_PARITY.md): report, snapshot, drift.
dev-parity:
	$(BASH) scripts/dev-harness/dev-parity.sh $(ARGS)


mobile-session:
	$(BASH) scripts/dev-harness/mobile-session.sh $(ARGS)


mobile-verify:
	$(BASH) scripts/dev-harness/mobile-verify.sh $(ARGS)

# Pipeline lab CLI (backend/testing/pipeline_lab); wrap heavy commands in omi-heavy.
.PHONY: pipeline-lab
pipeline-lab:
	cd backend && .venv/bin/python -m testing.pipeline_lab $(ARGS)

list-memory-scenarios:
	$(PYTHON_RUNNER) scripts/dev-harness/list-memory-scenarios.py

seed-memory-scenario:
	$(PYTHON_RUNNER) scripts/dev-harness/seed-memory-scenario.py $(SCENARIO)

reset-memory-scenario:
	$(PYTHON_RUNNER) scripts/dev-harness/reset-memory-scenario.py $(SCENARIO)

desktop-run-local:
	@if [ -n "$(DESKTOP_APP_NAME)" ]; then \
		OMI_APP_NAME="$(DESKTOP_APP_NAME)" $(BASH) scripts/dev-harness/desktop-run-local.sh "$(DESKTOP_USER)"; \
	else \
		$(BASH) scripts/dev-harness/desktop-run-local.sh "$(DESKTOP_USER)"; \
	fi

chat-first-e2e-fixture:
	PYTHON="$(PYTHON)" bash scripts/dev-harness/chat-first-e2e-fixture.sh "$(CHAT_FIRST_E2E_ACTION)" "$(CHAT_FIRST_E2E_CASE)" "$(CHAT_FIRST_E2E_SECONDS)"

run-canonical-maintenance:
	$(PYTHON_RUNNER) scripts/dev-harness/run-canonical-maintenance.py "$(MAINTENANCE_USER)"
