package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
)

// The selected route answers an affected build's old file in the form it keeps retrying
// (SCA-10562): after its own custody failure, and when the hop to backend-sync fails. The
// decisions are tested against Python in internal/api/synchttp.
func TestUploadWaveKeepsOldFilesRetrying(t *testing.T) {
	const fresh, old = "audio_omimobilebatch_pcm16_16000_1800000000.bin", "audio_omimobilebatch_pcm16_16000_1799700000.bin"
	f := openUpload(t)
	f.b.metrics = prometheus.NewRegistry()
	f.wave(t, func(*http.Request) (*http.Response, error) { return nil, errors.New("no route to backend-sync") })
	var raw []byte
	for _, raw = range recordedUploads(t)[0].Files {
		break
	}
	for _, tc := range []struct {
		name, file, header string
		converted          bool
	}{
		{"custody failure, old", old, "", true},
		{"custody failure, fresh", fresh, "", false},
		// A header Go does not own streams the body straight to backend-sync, so a failed
		// hop leaves no file name to read.
		{"failed hop", fresh, "X-Omi-Phone-First", true},
	} {
		f.objects.fail = f.objects.attempts + 1
		var body bytes.Buffer
		w := multipart.NewWriter(&body)
		part, err := w.CreateFormFile("files", tc.file)
		if err != nil {
			t.Fatal(err)
		}
		if _, err = part.Write(raw); err != nil {
			t.Fatal(err)
		}
		if err = w.Close(); err != nil {
			t.Fatal(err)
		}
		req := httptest.NewRequestWithContext(t.Context(), http.MethodPost, "/v2/sync-local-files", &body)
		req.Header.Set("Content-Type", w.FormDataContentType())
		req.Header.Set("Authorization", apitest.Bearer(uploadOwner))
		req.Header.Set("X-App-Platform", "ios")
		req.Header.Set("X-App-Build", "1898")
		if tc.header != "" {
			req.Header.Set(tc.header, "1")
		}
		out := httptest.NewRecorder()
		f.handler.ServeHTTP(out, req)
		var got struct {
			Code string `json:"code"`
			Wait int    `json:"retry_after_seconds"`
		}
		if json.Unmarshal(out.Body.Bytes(), &got) != nil || out.Code != 503 || out.Header().Get("Retry-After") != "30" ||
			(got.Code == "record_capture_pending" && got.Wait == 3600 && out.Header().Get("X-Omi-Record-Retry") == "missing-jobs-v1") != tc.converted {
			t.Errorf("%s: %d %v %s", tc.name, out.Code, out.Header(), out.Body)
		}
	}
	f.counts(t, 0, 0)
	families, err := f.b.metrics.Gather()
	if err != nil {
		t.Fatal(err)
	}
	counted := map[string]float64{}
	for _, family := range families {
		if family.GetName() != "omi_sync_upload_retry_mark_total" {
			continue
		}
		for _, metric := range family.GetMetric() {
			key := ""
			for _, label := range metric.GetLabel() {
				key += label.GetValue() + " "
			}
			counted[key] = metric.GetCounter().GetValue()
		}
	}
	for _, key := range []string{"ios_1898 POST converted sync_batch_unavailable ", "ios_1898 POST recent sync_batch_unavailable ", "ios_1898 POST converted unknown "} {
		if counted[key] != 1 {
			t.Errorf("%q counted %v", key, counted)
		}
	}
}
