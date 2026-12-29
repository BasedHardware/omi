package main

import (
	"encoding/json"
	"fmt"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/usercontentstore"
)

// As on main, keep the stored values until the tool resolves its caller's zone.
func TestMCPRecapStoredTimes(t *testing.T) {
	for _, value := range []any{time.Unix(1, 0).UTC(), "2026-07-03T06:45:00.123+05:30", "2026-07-03T01:15:00"} {
		row, ok := usercontentstore.MCPRecap(rpcDoc{"created_at": value, "generated_at": value}, false)
		if !ok || row["created_at"] != value || row["generated_at"] != value {
			t.Errorf("stored %v became %v", value, row)
		}
	}
}

// Recorded with port_goldens against Python POST /v1/mcp get_daily_summaries.
// All four *_at fields on all three rows represent the same instant.
func TestMCPRPCRecapTime(t *testing.T) {
	raw, err := os.ReadFile("testdata/mcp_recap_time.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases map[string]map[string]string
	if err = json.Unmarshal(raw, &cases); err != nil {
		t.Fatal(err)
	}
	f := newRPC(t)
	f.grant("app", "key")
	f.write("users/"+f.uid, rpcDoc{"time_zone": "Asia/Kathmandu"})
	values := []any{time.Date(2026, 7, 3, 1, 15, 0, 123000000, time.UTC), "2026-07-03T06:45:00.123+05:30", "2026-07-03T01:15:00.123"}
	for i, value := range values {
		id := fmt.Sprintf("r%d", i)
		f.write("users/"+f.uid+"/daily_summaries/"+id, rpcDoc{
			"id": id, "date": fmt.Sprintf("2026-07-0%d", 3-i), "created_at": value, "generated_at": value,
			"headline": "2026-07-03T06:45:00.123+05:30", "window_start": "2026-07-02T06:45:00.123+05:30",
			"conversation_refs": []rpcDoc{{"id": "c", "started_at": value}},
			"memories_learned":  []rpcDoc{{"memory_id": "m", "content": "memory", "captured_at": value}},
		})
	}
	for _, zone := range []string{"UTC", "America/New_York", "profile"} {
		t.Run(zone, func(t *testing.T) {
			out := f.call(f.key, recapTool, fmt.Sprintf(`{"timezone":%q}`, zone))
			var rpc struct {
				Result struct {
					StructuredContent struct {
						Rows []json.RawMessage `json:"daily_summaries"`
					} `json:"structuredContent"`
				} `json:"result"`
			}
			if err := json.Unmarshal([]byte(out), &rpc); err != nil || len(rpc.Result.StructuredContent.Rows) != len(values) {
				t.Fatalf("recaps: %v %s", err, out)
			}
			want := cases[zone]
			for i, row := range rpc.Result.StructuredContent.Rows {
				t.Run(fmt.Sprintf("r%d", i), func(t *testing.T) {
					for key, value := range want {
						checkMCPView(t, string(row), []string{fmt.Sprintf(`"%s":%q`, key, value)}, nil)
					}
					for _, key := range []string{"generated_at", "started_at", "captured_at"} {
						checkMCPView(t, string(row), []string{fmt.Sprintf(`"%s":%q`, key, want["created_at"])}, nil)
					}
				})
			}
		})
	}
}
