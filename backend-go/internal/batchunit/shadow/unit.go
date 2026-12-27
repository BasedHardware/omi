package shadow

import (
	"math"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batchunit"
)

// Incomplete identifies a ledger segment whose admission facts are missing or invalid.
// Field is a fixed field name and can be reported without exposing a segment ID.
type Incomplete struct {
	SegmentID string
	Field     string
}

// Plan turns the committed segment list into shadow units, in ledger order. Jobs can
// arrive in any order. A caller must also verify job ownership against its tenant.
func Plan(row LedgerRow, jobs []PythonJob) ([]batchunit.Unit, []Incomplete) {
	// backend/database/batch_pipeline_intake.py:346-372 binds segment ids to the ledger.
	if len(row.SegmentIDs) == 0 {
		return nil, []Incomplete{{Field: "segment_ids"}}
	}
	byID := make(map[string]PythonJob, len(jobs))
	for _, job := range jobs {
		byID[job.SegmentID] = job
	}
	var units []batchunit.Unit
	var incomplete []Incomplete
	for _, id := range row.SegmentIDs {
		unit, field := planUnit(id, byID[id])
		if field != "" {
			incomplete = append(incomplete, Incomplete{SegmentID: id, Field: field})
			continue
		}
		units = append(units, unit)
	}
	return units, incomplete
}

func planUnit(id string, job PythonJob) (batchunit.Unit, string) {
	route := batchunit.Route(job.Route)
	switch {
	case id == "":
		return batchunit.Unit{}, "segment_id"
	case !job.Exists:
		return batchunit.Unit{}, "job"
	case job.OwnerID == "":
		return batchunit.Unit{}, "owner_id"
	case !positiveBelow(job.CaptureAt, 253402300800): // End of year 9999.
		return batchunit.Unit{}, "capture_at"
	case !positiveBelow(job.DurationSeconds, float64(math.MaxInt64)/float64(time.Second)):
		return batchunit.Unit{}, "duration_seconds"
	case route != batchunit.Parakeet && route != batchunit.Provider:
		return batchunit.Unit{}, "stt_route"
	}

	// Python uses (capture_at, segment_id) for position
	// (backend/utils/batch_pipeline/merge.py:939-945). Round once at the shadow
	// boundary, keeping the original float available in the Python observation.
	seconds, fraction := math.Modf(job.CaptureAt)
	at := time.Unix(int64(seconds), int64(math.Round(fraction*1e6))*int64(time.Microsecond)).UTC()
	return batchunit.Unit{
		ID: id, Source: batchunit.Source{Ref: "py:" + id}, OrderAt: at,
		AudioDuration: time.Duration(math.Round(job.DurationSeconds * float64(time.Second))),
		Route:         route,
	}, ""
}

func positiveBelow(value, maxValue float64) bool {
	return value > 0 && value < maxValue
}
