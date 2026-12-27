package main

import (
	"encoding/json"
	"os"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
)

func TestPythonPCMAdmission(t *testing.T) {
	t.Parallel()
	data, err := os.ReadFile("testdata/pcm.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Raw   string `json:"raw"`
		Limit int64  `json:"limit"`
		Steps []struct {
			Size int64 `json:"size"`
			Tail bool  `json:"tail"`
			OK   bool  `json:"ok"`
			Used int64 `json:"used"`
		} `json:"steps"`
	}
	if err = json.Unmarshal(data, &cases); err != nil || len(cases) == 0 {
		t.Fatal(err)
	}
	for _, tc := range cases {
		var a adapterConfig
		if err = a.readCustody(env(custodyEnv(map[string]string{"PUSHER_STORAGE_PCM_BUDGET_MB": tc.Raw}))); err != nil {
			t.Fatal(err)
		}
		if a.pcmLimit != tc.Limit {
			t.Fatalf("%s limit %d want %d", tc.Raw, a.pcmLimit, tc.Limit)
		}
		b := pcmBudget{limit: a.pcmLimit}
		for i, step := range tc.Steps {
			ok := true
			if step.Size < 0 {
				b.settle(-step.Size)
			} else {
				ok = b.admit(step.Size, step.Tail)
			}
			if ok != step.OK || b.used != step.Used {
				t.Fatalf("%s step %d got %t/%d Python %t/%d", tc.Raw, i, ok, b.used, step.OK, step.Used)
			}
		}
	}
}

func TestLiveAdmissionRetriesOriginalWindow(t *testing.T) {
	e := openEmulatorCustody(t, pushdrecord.LeaseSettings{})
	e.set(t, conversationRef(t, "busy"), map[string]any{"record_lane_owner": "batch_live_v1"})
	c := e.socket(t, "busy")
	b := &pcmBudget{limit: 27 << 20}
	c.pcm = b
	live := b.limit - b.limit/4
	if !b.admit(live, false) {
		t.Fatal("occupy live budget")
	}
	result := make(chan error, 1)
	go func() { result <- c.cut(t.Context()) }()
	eventually(t, "storage refusal", func() bool { return value(e.m.pcmRefused.WithLabelValues("live")) > 0 })
	if len(e.marker(t, "busy")) != 0 || value(e.m.audioCommitted) != 0 {
		t.Fatal("refused window published")
	}
	b.settle(live)
	if err := <-result; err != nil {
		t.Fatal(err)
	}
	if b.used != 0 || value(e.m.audioCommitted) != 1 || value(e.m.pcmInflight) != 0 || e.marker(t, "busy")["conversation_id"] != "busy" {
		t.Fatal("window lost or committed twice")
	}
	c.tail(t.Context())
	c.drain(t.Context())
	if len(mapField(rowOf(t, e.raw, "busy"), "record_upload_sessions")) != 0 {
		t.Fatal("producer still held")
	}
}
