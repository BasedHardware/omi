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
IMAGE ?= omi-workerd:local
PLATFORM ?= linux/amd64

.PHONY: build image fmt vet lint arch test quick check deps linter test-public test-transcript-parity
.PHONY: cloud-doctor cloud-check parity parity-record parity-rerecord parity-selftest parity-drift parity-mutate parity-faults
# The recorder's interpreter: the backend virtualenv, relative to ../backend.
PYTHON ?= .venv/bin/python
RECORD = cd ../backend && ../backend-go/scripts/with-cloud.sh ../backend-go/scripts/with-firestore.sh env PYTHONPATH="../backend-go:$$PYTHONPATH" $(PYTHON) -m parity.record
need-unit = @test -n "$(UNIT)" || { echo "set UNIT=<unit-id> (see parity/units.json)" >&2; exit 2; }
build:
	$(GO) build -o bin/jobd ./cmd/jobd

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
# on a machine without the emulator; CI always runs them.
test: deps
	./scripts/with-postgres.sh ./scripts/with-firestore.sh ./scripts/with-redis.sh $(GO) test -race -count=1 ./...

# The tests that need no database, for a fast loop while editing pure code. Not a
# substitute for `make check`.
quick: deps
	$(GO) test -count=1 ./...
	@echo "quick: database tests were skipped. Run 'make check' before pushing."

check: vet lint arch test

test-public: build
	@test -n "$(KIT)" || { echo "set KIT=/path/to/kit" >&2; exit 2; }
	KIT="$(KIT)" GO="$(GO)" ./scripts/conformance.sh public

# PL-745: the serving Python callback and the Go worker both retain unreadable ciphertext.
test-transcript-parity:
	cd ../backend && bash test.sh tests/unit/test_enrichment_route.py::test_wrong_key_transcript_keeps_ciphertext_and_retries
	TEST_FIRESTORE_REQUIRED=1 ./scripts/with-postgres.sh ./scripts/with-firestore.sh $(GO) test -race -count=1 ./cmd/workerd

# --- Go port swarm: the parity harness (docs/port-lane.md) -------------------------------
# Is this machine worth driving? Read-only: tool versions, services, harness digest, scope.
cloud-doctor:
	@./scripts/cloud-doctor.sh

# `make check` the way a credential-free sandbox must run it: the Firestore emulator and
# Redis are required, so nothing skips silently, and root sessions use the system Postgres.
cloud-check:
	./scripts/with-cloud.sh $(MAKE) check

# How close is the Go draft of a unit to Python? Replays the unit's recorded cases against
# cmd/parityd from outside and ends with one PARITY line. No UNIT runs every unit. Exit 0
# only at score 1.00 with every gate held; 1 for differences; 2 when the run cannot be
# trusted (setup error, stale corpus, nothing executed). HELD_OUT=<dir> adds outside cases;
# MUTANT=<overlay.json> runs one mutant of the draft without touching the tree.
# make itself answers 2 for any failure: scripts/parity.sh run -unit <id> keeps the status.
parity:
	@./scripts/parity.sh run $(if $(UNIT),-unit $(UNIT)) $(if $(HELD_OUT),-held-out $(HELD_OUT)) $(if $(MUTANT),-overlay $(MUTANT))

# Write `then` for a unit's cases from the real Python backend on the Firestore emulator.
# Expected values come only from here; nobody types one. CASE=<id> records a single case.
parity-record:
	$(need-unit)
	$(RECORD) --unit $(UNIT) $(if $(CASE),--case $(CASE))

# Record the unit again, in reverse order, into a temp dir: every byte must match the corpus.
parity-rerecord:
	$(need-unit)
	$(RECORD) --unit $(UNIT) --check

# Does the comparator notice a wrong answer? Applies every mutation in parity/mutations.json
# to each recorded case it fits and requires a reported difference every time. Needs no Go
# draft and no service.
parity-selftest:
	$(need-unit)
	@./scripts/parity.sh selftest -unit $(UNIT)

# Has the Python a corpus was recorded from changed? Recomputes every manifest's
# python_sources digests. Needs no Python and no service.
parity-drift:
	@./scripts/parity.sh drift


# Do the unit's cases notice a broken draft? Up to 20 seeded mutants of its Go files, each
# built with `go build -overlay` (the tree never changes) and run against the corpus. Appends
# mutants_killed=k/n to the PARITY line and fails unless replay kills every must-kill mutant
# and at least 80% are killed overall. See parity/README.md for the package-test oracle.
# SEED=<n> draws other mutants.
parity-mutate:
	$(need-unit)
	@./scripts/parity.sh mutate -unit $(UNIT) $(if $(SEED),-seed $(SEED))

# Does a recoverable unit recover? Schedules one crash and one transient error at every port
# call of every case (through cmd/parityd's Faults.At hook), redelivers a failed request, and
# requires the documents left behind to equal the no-fault `then` with no outbound call
# repeated. A failing schedule is saved under parity/faults/<unit>/failing/ and replayed first
# on every later run. Only for units marked recoverable in parity/units.json.
parity-faults:
	$(need-unit)
	@./scripts/parity.sh faults -unit $(UNIT) $(if $(SEED),-seed $(SEED))

# Needs the pinned libopus and ONNX Runtime used by Dockerfile.listend.
.PHONY: test-listend-native
test-listend-native:
	CGO_ENABLED=1 $(GO) test -race -count=1 -tags libopus,silero ./cmd/listend ./internal/stream/listen/... ./internal/adapters/opusdec ./internal/adapters/silero
