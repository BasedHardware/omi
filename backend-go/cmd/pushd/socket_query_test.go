package main

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"os"
	"strings"
	"testing"

	"github.com/coder/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdowner"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

func socketSettings(t *testing.T) sinks {
	t.Helper()
	b := docstoretest.Open(t)
	s := shadowSinks(pushd.Settings{})
	s.settings = fencedSettings{owner: pushdowner.Store{Docs: b.Store, Clock: clock.System{}}, inner: s.settings}
	return s
}

func TestSocketQueryPython(t *testing.T) {
	t.Parallel()
	h := startHarness(t, testConfig(), socketSettings(t))
	data, err := os.ReadFile("testdata/socket/queries.json")
	if err != nil {
		t.Fatal(err)
	}
	type queryCase struct {
		Query    string `json:"query"`
		Code     int    `json:"code"`
		Reason   string `json:"reason"`
		Timeline bool   `json:"timeline"`
	}
	var cases []queryCase
	if err := json.Unmarshal(data, &cases); err != nil || len(cases) == 0 {
		t.Fatalf("Python queries: %v", err)
	}
	cases = append(cases,
		queryCase{Query: "&sample_rate=" + strings.Repeat("8", 4300), Code: 1008, Reason: "Invalid sample rate"},
		queryCase{Query: "&sample_rate=" + strings.Repeat("8", 4301), Code: 403},
		queryCase{Query: "&sample_rate=-" + strings.Repeat("8", 4300), Code: 403},
		queryCase{Query: "&sample_rate=" + strings.Repeat("0", 4301) + "8000", Code: 1000},
	)
	for _, tc := range cases {
		t.Run(tc.Query[:min(60, len(tc.Query))], func(t *testing.T) {
			t.Parallel()
			ctx, cancel := context.WithTimeout(t.Context(), ioTimeout)
			defer cancel()
			addr := "ws" + strings.TrimPrefix(h.http.URL, "http") + "/v1/trigger/listen?uid=123" + tc.Query
			ws, resp, dialErr := websocket.Dial(ctx, addr, nil)
			closeBody(t, resp)
			if dialErr != nil {
				if tc.Code != http.StatusForbidden || resp == nil || resp.StatusCode != tc.Code {
					t.Fatal(dialErr)
				}
				return
			}
			if tc.Timeline && string(readOne(t, ws)) != string(pushd.AudioTimelineAckFrame()) {
				t.Fatal("missing 202")
			}
			if tc.Code == 1000 {
				send(t, ws, frameOf(pushd.OpProcess, `{"conversation_id":"r","record_close_only":true,"request_id":"probe","phase":"prepare","watermark":0}`))
				readOne(t, ws)
				hangUp(t, ws)
				return
			}
			if tc.Code == http.StatusForbidden {
				hangUp(t, ws)
				t.Fatal("unexpected upgrade")
			}
			_, _, readErr := ws.Read(ctx)
			if closeErr, ok := errors.AsType[websocket.CloseError](readErr); !ok || int(closeErr.Code) != tc.Code || closeErr.Reason != tc.Reason {
				t.Errorf("close = %v, want %d %q", readErr, tc.Code, tc.Reason)
			}
		})
	}
}
