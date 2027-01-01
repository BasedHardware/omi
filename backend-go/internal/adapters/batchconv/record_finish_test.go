package batchconv

import (
	"bytes"
	"encoding/json"
	"maps"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestFinishMatchesPython(t *testing.T) {
	var data struct {
		Base   map[string]any `json:"base"`
		Window map[string]any `json:"window"`
		Cases  []struct {
			Name     string         `json:"name"`
			Locked   bool           `json:"locked"`
			Silent   bool           `json:"silent"`
			Fields   map[string]any `json:"fields"`
			Expected map[string]any `json:"expected"`
		} `json:"cases"`
	}
	d := json.NewDecoder(bytes.NewReader(mustReadOracle(t, "../../batchcompare/testdata/record/finish.json")))
	d.UseNumber()
	if err := d.Decode(&data); err != nil {
		t.Fatal(err)
	}
	for _, tc := range data.Cases {
		t.Run(tc.Name, func(t *testing.T) {
			row := oracleRow(data.Base)
			maps.Copy(row, oracleRow(tc.Fields))
			want := maps.Clone(row)
			maps.Copy(want, oracleRow(tc.Expected))
			now := value[time.Time](row, "finished_at")
			c := recordCompletion{revision: 7, silent: tc.Silent, stop: &session.Finish{JobID: "job", Revision: 1, UploadRevision: 7, SealedAt: session.FloatOf(row["record_sealed_at"])}}
			reads := 0
			window := func(id string) (session.FinishWindow, error) {
				reads++
				if id != "live" {
					t.Fatal(id)
				}
				live := oracleRow(data.Window)
				live["is_locked"] = tc.Locked
				return finishWindow(live), nil
			}
			for range 2 {
				if err := c.apply(row, "record", now, window); err != nil {
					t.Fatal(err)
				}
				if !wireValuesEqual(row, want) {
					t.Fatalf("got %#v want %#v", row, want)
				}
			}
			if reads > 1 || (!tc.Silent && reads != 0) {
				t.Fatalf("window reads %d", reads)
			}
		})
	}
}

func TestLandedSealTracksDrainedRevision(t *testing.T) {
	for _, revision := range []int64{0, 6, 7} {
		row := map[string]any{"record_audio_closed": true, "record_sealed_at": 42.0, "record_upload_revision": int64(7)}
		c := recordCompletion{revision: revision, recordingSession: "session"}
		c.publishLanded(row)
		if (row["record_units_landed_seal_at"] == 42.0) != (revision == 7) || (row["go_recording_state"] == "words_saved") != (revision == 7) {
			t.Fatal(revision, row)
		}
	}
}

func TestLandedSealWithoutRecordingReads(t *testing.T) {
	row := map[string]any{"record_audio_closed": true, "record_sealed_at": 42.0, "record_upload_revision": int64(7)}
	recordCompletion{revision: 7}.publishLanded(row)
	if row["record_units_landed_seal_at"] != nil || row["go_recording_state"] != nil {
		t.Fatal(row)
	}
}
