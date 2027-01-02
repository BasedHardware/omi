package sessionstore

import (
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

// Include the whole file without a target as well as the named cuts. The
// time-only check must catch a deletion under a different conversation id.
func recordingCaptures(edges []float64, cuts []rules.RecordingCut) []pg.SessionCapture {
	spans := []pg.SessionCapture{{Start: edges[0], End: edges[len(edges)-1]}}
	for _, c := range cuts {
		spans = append(spans, pg.SessionCapture{Start: edges[c.First], End: edges[c.Limit], Target: c.ID})
	}
	return spans
}
