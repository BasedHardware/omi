package main

import (
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"fmt"
	"net/http"
	"strings"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestPythonCommitLostResponseThenApidRetry(t *testing.T) {
	f := openUpload(t)
	item := recordedUploads(t)[0]
	// Python's wave output for the PCM fixture, passed through workerd's intake
	// without an apid original generation.
	wav, err := base64.StdEncoding.DecodeString("UklGRiwAAABXQVZFZm10IBAAAAABAAEAgD4AAAB9AAACABAAZGF0YQgAAAD//yIAyAC7/Q==")
	if err != nil {
		t.Fatal(err)
	}
	key := session.Key(uploadOwner, 1800000000, sha256.Sum256(wav))
	engine := session.Intake{Queue: f.b.jobs, Store: sessionstore.New(f.b.audioPool, f.b.jobs), Objects: f.objects}
	meta, err := json.Marshal(session.Metadata{EngineEpoch: 2, PrivacyGeneration: 1, Language: "multi"})
	if err != nil {
		t.Fatal(err)
	}
	_, err = engine.AdmitUpload(t.Context(), uploadOwner, []session.Audio{{Bytes: wav, Duration: 0.00025, CaptureStart: 1800000000, Metadata: meta, Route: session.GPU}},
		session.UploadDetails{Files: 1, Lane: "backfill", ContentID: item.Content, EngineEpoch: 2, Keys: []session.IdempotencyKey{key}})
	if err != nil {
		t.Fatal(err)
	}
	attempts := f.objects.attempts
	out := f.post(t, item, "")
	if out.Code != 202 || !strings.Contains(out.Body.String(), fmt.Sprint(item.Start["job_id"])) || attempts != f.objects.attempts {
		t.Fatalf("retry status %d, additional stages %d", out.Code, f.objects.attempts-attempts)
	}
	f.counts(t, 1, 1)
}

func TestSyncUploadRouteCounter(t *testing.T) {
	t.Setenv("GO_BATCH_ROUTE_METRICS_ENABLED", "true")
	f := openUpload(t)
	// As in batch.server, open dependencies, create the registry, then bind the unit.
	f.b.metrics = prometheus.NewRegistry()
	f.bind(t)
	item := recordedUploads(t)[0]
	for range 2 {
		if out := f.post(t, item, ""); out.Code != http.StatusAccepted {
			t.Fatalf("upload status %d", out.Code)
		}
	}
	families, err := f.b.metrics.Gather()
	if err != nil {
		t.Fatal(err)
	}
	var admitted float64
	for _, family := range families {
		if family.GetName() == "omi_go_batch_route_chunks_total" {
			for _, metric := range family.GetMetric() {
				for _, label := range metric.GetLabel() {
					if label.GetName() == "outcome" && label.GetValue() == "admitted" {
						admitted += metric.GetCounter().GetValue()
					}
				}
			}
		}
	}
	if admitted == 0 || admitted != float64(len(item.Digests)) {
		t.Fatalf("new admissions after retry = %v, want %d", admitted, len(item.Digests))
	}
}

func TestReceiptAfterCollisionUpload(t *testing.T) {
	f := openUpload(t)
	const name = "audio_omimobilebatch_pcm16_16000_1800000000_u2.bin"
	raw := fixture(t, "pcm").Files[latePart]
	item := uploadFixture{Files: map[string][]byte{name: raw}}
	handle := jobOf(t, f.post(t, item, ""), "queued")
	// After a lost POST reply the phone still has the original basename.
	if got := jobOf(t, f.probe(t, item), "queued"); got != handle {
		t.Fatalf("receipt %q, want %q", got, handle)
	}
	item.Files[name] = append(item.Files[name], 1)
	if out := f.probe(t, item); out.Code != http.StatusNoContent {
		t.Fatalf("changed bytes got %d", out.Code)
	}
	f.counts(t, 1, 1)
}
