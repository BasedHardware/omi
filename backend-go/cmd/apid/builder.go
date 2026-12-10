package main

import (
	"errors"
	"fmt"
	"log/slog"
	"sort"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// lookupEnv reads one environment variable. The process environment is read through it and
// nowhere else.
type lookupEnv func(string) (string, bool)

// ownUnit is the name the process's own configuration keys are recorded under.
const ownUnit = "apid"

// mount is one row of the generated list in units_gen.go: a unit's mount file and the one
// function it declares.
type mount struct {
	// name is the mount file's suffix, mount_<name>.go.
	name string
	// build returns the unit. It does no I/O.
	build func(*builder) (apix.Unit, error)
}

// builder is what a unit's mount function receives: the shared dependencies and the only
// way to read configuration. It is used on one goroutine, before the server starts.
//
// Docs, Redis and Queue are nil when apid only prints (-print-env, -print-routes), so a mount
// function passes them to adapter constructors and never calls them itself.
type builder struct {
	// Docs is the Firestore store every adapter writes tenant data through.
	Docs *docstore.Store
	// Redis is the shared Redis client.
	Redis *redisx.Client
	// Queue is nil: no mounted unit declares a job kind yet (docs/ports/integration/DESIGN.md).
	Queue *queue.Store
	// Clock is the process clock.
	Clock clock.Clock
	// Log is the process logger.
	Log *slog.Logger

	lookup lookupEnv
	// unit is the unit whose keys Env is recording.
	unit string
	keys []envKey
}

// envKey is one configuration key a unit read. The value is never kept: it may be a secret.
type envKey struct{ unit, key string }

func newBuilder(lookup lookupEnv, c clock.Clock, log *slog.Logger) *builder {
	return &builder{Clock: c, Log: log, lookup: lookup, unit: ownUnit}
}

// Env reads one configuration key and records that the unit being mounted read it. It is the
// only way a mount file reads configuration, so `apid -print-env` lists every key with its
// unit. Read every key a unit needs before validating any, so a missing one does not hide
// the keys after it from that list.
func (b *builder) Env(key string) (value string, ok bool) {
	b.keys = append(b.keys, envKey{unit: b.unit, key: key})
	return b.lookup(key)
}

// mounted is a unit a mount function returned.
type mounted struct {
	// file is the mount file's suffix.
	file string
	unit apix.Unit
}

// mountAll runs every mount function in list order and returns the units. A failure does not
// stop the others, so one run reports every unit that cannot mount; the units that did are
// returned with the joined error.
func (b *builder) mountAll(list []mount) ([]mounted, error) {
	defer func() { b.unit = ownUnit }()
	var units []mounted
	var failures []error
	names := map[string]string{}
	for _, m := range list {
		b.unit = m.name
		unit, err := m.build(b)
		switch {
		case err != nil:
			failures = append(failures, fmt.Errorf("mount_%s.go: %w", m.name, err))
		case unit.Name == "":
			failures = append(failures, fmt.Errorf("mount_%s.go: the unit has no name", m.name))
		case names[unit.Name] != "":
			failures = append(failures, fmt.Errorf("mount_%s.go: unit %q is already mounted by mount_%s.go",
				m.name, unit.Name, names[unit.Name]))
		default:
			names[unit.Name] = m.name
			units = append(units, mounted{file: m.name, unit: unit})
		}
	}
	return units, errors.Join(failures...)
}

// envLines lists every key read so far as "unit<TAB>KEY", sorted and without repeats.
func (b *builder) envLines() []string {
	seen := map[envKey]bool{}
	var lines []string
	for _, k := range b.keys {
		if !seen[k] {
			seen[k] = true
			lines = append(lines, k.unit+"\t"+k.key)
		}
	}
	sort.Strings(lines)
	return lines
}
