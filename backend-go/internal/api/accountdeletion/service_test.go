package accountdeletion

import (
	"bytes"
	"context"
	"encoding/json"
	"os"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

func TestInventory(t *testing.T) {
	want, err := os.ReadFile("testdata/python_inventory.txt")
	if err != nil {
		t.Fatal(err)
	}
	var got strings.Builder
	for _, target := range Inventory() {
		got.WriteString(target.Kind + " " + target.Name + "\n")
	}
	if got.String() != string(want) {
		t.Fatal("review inventory against Python erasure and portability sources")
	}
}

type source struct{ snap Snapshot }

func (s source) Snapshot(context.Context, apix.Call) (Snapshot, error)   { return s.snap, nil }
func (source) Pixels(context.Context, apix.Call, string) ([]byte, error) { return []byte("pixel"), nil }

func TestExport(t *testing.T) {
	ctx := t.Context()
	c := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	want, err := os.ReadFile("testdata/export.json")
	if err != nil {
		t.Fatal(err)
	}
	src := source{Snapshot{Rows: map[string][]Record{}}}
	data, err := Export(ctx, c, src, false)
	if err != nil {
		t.Fatal(err)
	}
	var pretty bytes.Buffer
	if err = json.Indent(&pretty, data, "", "  "); err != nil || !bytes.Equal(pretty.Bytes(), bytes.TrimSpace(want)) {
		t.Fatalf("export %s: %v", data, err)
	}
	frame := Record{"state": "uploaded"}
	src.snap.Rows["frame_requests"] = []Record{frame}
	if data, err = Export(ctx, c, src, true); err == nil || data != nil {
		t.Fatal("missing image accepted")
	}
	frame["storage_id"] = "stored"
	data, err = Export(ctx, c, src, true)
	if err != nil || !bytes.Contains(data, []byte("cGl4ZWw=")) || !bytes.HasSuffix(data, []byte(`"export_complete": true}`)) {
		t.Fatalf("stream %s: %v", data, err)
	}
}

func TestExportDropsSoftDeleted(t *testing.T) {
	ctx := t.Context()
	c := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	src := source{Snapshot{Rows: map[string][]Record{
		"conversations": {{"id": "kept", "discarded": true}, {"id": "gone", "deleted": true}, {"id": "false", "deleted": false}, {"id": "failed", "status": "failed"}, {"id": "done", "status": "completed"}},
		"action_items":  {{"id": "kept"}, {"id": "gone", "deleted": true}, {"id": "empty", "deleted": ""}},
		"people":        {{"id": "dismissed", "deleted": true, "is_dismissed": true}},
	}}}
	data, err := Export(ctx, c, src, false)
	if err != nil {
		t.Fatal(err)
	}
	var doc struct {
		Conversations, ActionItems, People []Record
	}
	if err = json.Unmarshal(data, &struct {
		Conversations *[]Record `json:"conversations"`
		ActionItems   *[]Record `json:"action_items"`
		People        *[]Record `json:"people"`
	}{&doc.Conversations, &doc.ActionItems, &doc.People}); err != nil {
		t.Fatal(err)
	}
	ids := func(rows []Record) (out []string) {
		for _, row := range rows {
			out = append(out, textField(row["id"]))
		}
		return out
	}
	// Python drops soft-deleted conversations and action items and failed
	// conversations only; discarded conversations and other sections stay portable.
	if got := strings.Join(ids(doc.Conversations), ","); got != "kept,false,done" {
		t.Errorf("conversations = %s", got)
	}
	if got := strings.Join(ids(doc.ActionItems), ","); got != "kept,empty" {
		t.Errorf("action_items = %s", got)
	}
	if got := strings.Join(ids(doc.People), ","); got != "dismissed" {
		t.Errorf("people = %s", got)
	}
}

func TestExportPackedAndDamagedAudio(t *testing.T) {
	ctx := t.Context()
	c := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	makeRow := func(id, spans string) Record {
		return Record{"id": id, "text": "kept", "audio_files": []any{Record{"chunk_timestamps": []any{10.1249, 12.5}, "chunk_spans": spans}}}
	}
	src := source{Snapshot{Rows: map[string][]Record{"conversations": {makeRow("bad", "z1:bad"), makeRow("good", "z1:eJxzUHFgAAEH9QMQWpMBQms3gGkAOpEDIA==")}}}}
	for _, stream := range []bool{true, false} {
		data, err := Export(ctx, c, src, stream)
		var doc struct{ Conversations []Record }
		if err != nil || json.Unmarshal(data, &doc) != nil || len(doc.Conversations) != 2 || bytes.Contains(data, []byte("z1:")) {
			t.Fatalf("invalid export: %v", err)
		}
		if doc.Conversations[0]["audio_status"] != "sound unavailable" || doc.Conversations[0]["text"] != "kept" || !bytes.Contains(data, []byte(`"start":10.125`)) {
			t.Fatal("lost speech or exact bounds")
		}
	}
}
