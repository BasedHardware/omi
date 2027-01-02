# backend-go: one command per job. `make check` is what CI runs and what you run before pushing.
GO ?= go
GOLANGCI_VERSION := v2.15.0
GOLANGCI_MODULE := github.com/golangci/golangci-lint/v2/cmd/golangci-lint@$(GOLANGCI_VERSION)
# Pinned and run through the module cache, so every machine lints with the same binary.
GOLANGCI ?= $(GO) run $(GOLANGCI_MODULE)
# A fetch-only command, retried when a download dies in transit: the go command
# fetches each missing module once and does not retry it itself.
RETRY_DOWNLOAD := ./scripts/retry-download.sh
# The conformance kit (stub server, vectors, black-box suites). Optional.
KIT ?=
# Empty lets the go command replay a cached pass; -count=1 runs every test again.
# It reaches only the packages whose inputs the cache key holds, which
# scripts/package_sets.py picks. The others always run again.
GO_TEST_COUNT ?=
IMAGE ?= omi-workerd:local
PLATFORM ?= linux/amd64

.PHONY: build image fmt vet lint arch test quick check deps linter test-public test-transcript-parity
build:
	$(GO) build -o bin/apid ./cmd/apid
	$(GO) build -o bin/jobd ./cmd/jobd
	$(GO) build -o bin/maintd ./cmd/maintd

image:
	docker build --platform "$(PLATFORM)" --tag "$(IMAGE)" .

fmt:
	$(GOLANGCI) fmt ./...

vet: deps
	$(GO) vet ./...

# Fetch every input the checks build from before a check runs, so a transient
# download failure is retried instead of failing the check (scripts/retry-download.sh).
# Each check declares this edge itself, so it also holds under `make -j`, and a
# check run alone on a cold machine fetches the same way. Checks themselves are
# never retried: a real finding still fails once, on its own output.
deps:
	$(RETRY_DOWNLOAD) $(GO) mod download

# The linter is not a dependency of this module, so its own module graph is
# fetched on a machine that has never linted. Only lint needs it.
linter:
	$(RETRY_DOWNLOAD) $(GO) run $(GOLANGCI_MODULE) --version

lint: deps linter
	$(GOLANGCI) run ./...

# Structural rules a linter cannot express: see tools/archcheck.
arch: deps
	$(GO) run ./tools/archcheck .

# Every test, with the race detector, against Postgres 16, the Firestore emulator and Redis.
# Each script uses the server named in its variable (TEST_DATABASE_URL, FIRESTORE_EMULATOR_HOST,
# REDIS_TEST_ADDR)
# when set and otherwise starts a private one for the run. A run with no Postgres fails: it is
# never reported as a pass with the database tests skipped. Firestore tests skip with a notice
# on a machine without the emulator; CI always runs them. The first command covers the packages
# that use no service, so it starts none. cmd/workerd alone takes 5 to 9 minutes on a CI runner,
# too near to go test's own limit of 10.
# Packages already run concurrently against the same services. Avoid multiplying that
# load by GOMAXPROCS again inside each package: a late privacy read defers a vendor
# send, and a late Redis write drops a best-effort invalidation from parity replays.
test: deps
	packages=$$(python3 scripts/package_sets.py cached) && \
		$(GO) test -race $(GO_TEST_COUNT) $$packages
	packages=$$(python3 scripts/package_sets.py fresh) && \
		./scripts/with-postgres.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh \
			$(GO) test -race -count=1 -parallel=1 -timeout=20m $$packages

# The tests that need no database, for a fast loop while editing pure code. Not a
# substitute for `make check`.
quick: deps
	$(GO) test -count=1 ./...
	@echo "quick: database tests were skipped. Run 'make check' before pushing."

# Lint comes first: it is the most common failure and needs no service. CI runs it as a step
# of its own before it installs anything the tests need, then runs `make -o lint check`.
check: lint vet arch check-dockerignore verify-rollout-contracts apiddiff apiddiff-lifecycle test

.PHONY: verify-pr
verify-pr:
	./scripts/verify-pr-ready.sh

test-public: build
	@test -n "$(KIT)" || { echo "set KIT=/path/to/kit" >&2; exit 2; }
	KIT="$(KIT)" GO="$(GO)" ./scripts/conformance.sh public

# PL-745: the serving Python callback and the Go worker both retain unreadable ciphertext.
test-transcript-parity:
	cd ../backend && bash test.sh tests/unit/test_enrichment_route.py::test_wrong_key_transcript_keeps_ciphertext_and_retries
	TEST_FIRESTORE_REQUIRED=1 ./scripts/with-postgres.sh ./scripts/with-firestore.sh $(GO) test -race -count=1 ./cmd/workerd

# Needs the pinned libopus and ONNX Runtime used by Dockerfile.listend, on amd64:
# the PCM comparison with Python's libopus is not byte-exact on arm64.
# The nightly run of backend-go-checks.yml runs it inside that image's build stage.
.PHONY: test-listend-native
test-listend-native:
	CGO_ENABLED=1 $(GO) test -race -count=1 -tags libopus,silero ./cmd/listend ./cmd/audiomerged ./internal/stream/listen/... ./internal/adapters/opusdec ./internal/adapters/silero

.PHONY: verify-rollout-contracts rolloutcheck check-dockerignore apiddiff
verify-rollout-contracts: rolloutcheck

rolloutcheck: deps
	$(GO) run ./tools/rolloutcheck

check-dockerignore:
	python3 scripts/check-dockerignore.py

apiddiff: SHELL := /bin/bash
apiddiff: deps
	set -o pipefail && $(GO) run ./cmd/apid --dump-routes --mode=read-only | \
		$(GO) run ./cmd/apiddiff --require-coverage --coverage-only --cases scripts/parity/read-only.jsonl

.PHONY: apiddiff-lifecycle
apiddiff-lifecycle: deps
	GO="$(GO)" ./scripts/apiddiff-lifecycle.sh
