package userstailstore

import (
	"encoding/json"
	"math"
	"slices"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (r *purgeRun) trimIntake(tx *docstore.Tx, ref docstore.Ref, ns string, d doc, segments []string) error {
	ids := field[[]any](d, "segment_ids")
	ranges := field[[]any](d, "record_ranges")
	var keep []string
	var aligned []any
	var seconds float64
	for i, v := range ids {
		id, ok := v.(string)
		if !ok {
			return errUnsupported
		}
		if slices.Contains(segments, id) {
			continue
		}
		jobRef, err := docstore.Doc(ns+"_jobs", id)
		if err != nil {
			return err
		}
		var job doc
		if _, err = tx.Get(jobRef, &job); err != nil {
			return err
		}
		duration := field[float64](job, "duration_seconds") + float64(field[int64](job, "duration_seconds"))
		if duration > 0 && !math.IsInf(duration, 1) {
			seconds += duration
		}
		keep = append(keep, id)
		if len(ranges) == len(ids) {
			aligned = append(aligned, ranges[i])
		}
	}
	if len(keep) == 0 {
		return tx.Delete(ref)
	}
	d["segment_ids"], d["total_audio_seconds"] = keep, seconds
	delete(d, "record_ranges")
	if len(aligned) > 0 {
		d["record_ranges"] = aligned
	}
	if slices.Contains(segments, field[string](d, "record_partial_parent")) {
		delete(d, "record_partial_parent")
	}
	if err := trimMetadata(d, segments); err != nil {
		return err
	}
	return tx.Set(ref, d)
}

func trimMetadata(d doc, segments []string) error {
	const runs = "frame_outcome_runs_v1"
	for _, k := range []string{"repair_languages", "language_receipts", "frame_outcome_text_v1", runs} {
		entries := field[doc](d, k)
		if k == runs {
			if err := json.Unmarshal([]byte(field[string](d, k)), &entries); err != nil {
				entries = nil
			}
		}
		for _, id := range segments {
			delete(entries, id)
		}
		switch {
		case entries == nil || len(entries) == 0 && k != "repair_languages":
			delete(d, k)
		case k == runs:
			data, err := json.Marshal(entries)
			if err != nil {
				return err
			}
			d[k] = string(data)
		}
	}
	return nil
}
