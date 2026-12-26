package pushdrecord

import (
	"encoding/json"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/google/uuid"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

func TestPythonLateCapture(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("../../../cmd/pushd/testdata/recovery.json")
	if err != nil {
		t.Fatal(err)
	}
	var trace struct {
		Policy row `json:"policy"`
		Cases  []struct {
			CID    string `json:"cid"`
			Mode   string `json:"mode"`
			Seed   row    `json:"seed"`
			Stored []row  `json:"stored"`
			Late   bool   `json:"late"`
		} `json:"cases"`
	}
	if err = json.Unmarshal(data, &trace); err != nil || len(trace.Cases) == 0 {
		t.Fatal("invalid recovery trace", err)
	}
	for _, tc := range trace.Cases {
		t.Run(tc.CID, func(t *testing.T) {
			t.Parallel()
			b, s := recordBench(t)
			s.Leases = LeaseSettings{Mode: tc.Mode, ServePercent: "100", Seconds: "3600"}
			_, segment := recordIdentity("owner", tc.CID)
			paths := []string{
				"users/owner/conversations/" + tc.CID,
				s.jobs() + "/" + segment,
				s.jobs() + "/" + digest("record-lease-recovery-v1:owner:"+tc.CID),
				"users/owner/episode_links/" + tc.CID,
				"users/owner/episode_links/home_feed_control",
			}
			write(t, b, "users/owner", row{})
			write(t, b, paths[0], row{
				"id": tc.CID, "record_lane_owner": "batch_live_v1", "private_cloud_sync_enabled": true,
				"record_audio_closed": true, "finished_at": time.Unix(9800, 0).UTC(), "record_upload_revision": 2,
				"home_source_version": "initial", "home_list_transcript": "cached", "home_list_transcript_source_version": "initial",
			})
			write(t, b, paths[3], row{"home_dirty": false, "episode_id": "e"})
			write(t, b, paths[4], row{"generation": "initial", "ready": true, "schema": 1})
			tc.Seed["policy"] = trace.Policy
			if revision, ok := tc.Seed["record_input_upload_revision"].(float64); ok {
				tc.Seed["record_input_upload_revision"] = int64(revision)
			}
			write(t, b, paths[1], tc.Seed)
			var version, generation any
			for attempt := range 2 {
				ok, late, beginErr := s.Begin(t.Context(), "owner", tc.CID, "t")
				if beginErr != nil || !ok || late != tc.Late {
					t.Fatalf("begin=%t late=%t want %t err=%v", ok, late, tc.Late, beginErr)
				}
				source, control := read(t, b, paths[0]), read(t, b, paths[4])
				if attempt == 0 {
					version, generation = source["home_source_version"], control["generation"]
				} else if version != source["home_source_version"] || generation != control["generation"] {
					t.Fatal("retry rotated a Home version")
				}
			}
			for i, path := range paths {
				snap, getErr := b.Raw.Doc(path).Get(t.Context())
				if status.Code(getErr) == codes.NotFound && tc.Stored[i] == nil {
					continue
				}
				if getErr != nil {
					t.Fatal(getErr)
				}
				if (i == 1 || i == 2) && tc.Stored[i] != nil {
					tc.Stored[i]["policy"] = trace.Policy
				}
				actual := snap.Data()
				if field := map[int]string{0: "home_source_version", 4: "generation"}[i]; field != "" {
					raw, ok := actual[field].(string)
					if !ok {
						t.Fatalf("missing %s", field)
					}
					id, parseErr := uuid.Parse(raw)
					if parseErr != nil || id.Version() != 4 || strings.ReplaceAll(id.String(), "-", "") != raw {
						t.Fatalf("unexpected %s: %q", field, raw)
					}
					actual[field] = "<uuid4>"
				}
				got, encErr := json.Marshal(actual)
				if encErr != nil {
					t.Fatal(encErr)
				}
				want, encErr := json.Marshal(tc.Stored[i])
				if encErr != nil {
					t.Fatal(encErr)
				}
				if string(got) != string(want) {
					t.Errorf("row %d got %s Python %s", i, got, want)
				}
			}
		})
	}
}
