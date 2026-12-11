package main

import (
	"context"
	"io"
	"strings"
)

// cmdDrift recomputes every manifest's python_sources digests. It needs no Python: a
// mismatch means the Python a corpus was recorded from has changed, and the unit's cases
// must be recorded again before its score means anything.
func cmdDrift(_ context.Context, t tree, _ []string, stdout, stderr io.Writer) int {
	reg, err := t.registry()
	if err != nil {
		return setupError(stderr, err)
	}
	out := &printer{w: stdout}
	units, staleUnits := 0, 0
	for _, id := range reg.ids() {
		corp, err := loadCorpus(t.corpusDir(id))
		if err != nil {
			return setupError(stderr, err)
		}
		if corp.manifest == nil {
			continue
		}
		units++
		stale, err := corp.staleSources(t)
		if err != nil {
			return setupError(stderr, err)
		}
		if len(stale) > 0 {
			staleUnits++
			out.f("STALE unit=%s sources=%s (make parity-record UNIT=%s, then read the diff)\n", id, strings.Join(stale, ","), id)
		}
	}
	out.f("DRIFT units=%d stale=%d\n", units, staleUnits)
	if staleUnits > 0 {
		return finish(stderr, out, exitDiff)
	}
	return finish(stderr, out, exitOK)
}
