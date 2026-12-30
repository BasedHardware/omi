package accountdeletionstore

import (
	"bytes"
	"context"
	"encoding/json"
	"testing"

	api "github.com/BasedHardware/omi/backend-go/internal/api/accountdeletion"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

type packedSource struct {
	Exporter
	snap api.Snapshot
}

func (s packedSource) Snapshot(context.Context, apix.Call) (api.Snapshot, error) {
	return s.snap, nil
}

func TestExportPackedAndDamagedAudio(t *testing.T) {
	ctx := t.Context()
	c := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	makeRow := func(id, spans string) api.Record {
		return api.Record{"id": id, "text": "kept", "audio_files": []any{api.Record{"chunk_timestamps": []any{10.1249, 12.5}, "chunk_spans": spans}}}
	}
	src := packedSource{snap: api.Snapshot{Rows: map[string][]api.Record{"conversations": {makeRow("bad", "z1:bad"), makeRow("good", "z1:eJxzUHFgAAEH9QMQWpMBQms3gGkAOpEDIA==")}}}}
	for _, stream := range []bool{true, false} {
		damaged := 0
		src.ObserveDamage = func() { damaged++ }
		data, err := api.Export(ctx, c, src, stream)
		var doc struct {
			Conversations []api.Record `json:"conversations"`
		}
		if err != nil || json.Unmarshal(data, &doc) != nil || len(doc.Conversations) != 2 || bytes.Contains(data, []byte("z1:")) {
			t.Fatalf("invalid export: %v", err)
		}
		if damaged != 1 {
			t.Fatalf("counted %d damaged files, want one", damaged)
		}
		if doc.Conversations[0]["audio_status"] != "sound unavailable" || doc.Conversations[0]["text"] != "kept" || !bytes.Contains(data, []byte(`"start":10.125`)) {
			t.Fatal("lost speech or exact bounds")
		}
	}
}
