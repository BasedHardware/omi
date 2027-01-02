package apidreplay

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os/exec"
	"strings"
	"sync"
	"testing"

	"github.com/BasedHardware/omi/backend-go/cmd/internal/playbackwire"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func TestAudioFile(t *testing.T) {
	t.Parallel()
	replay(t, unpackCases(t, "audio-file"), func(t *testing.T, e env) apix.Unit {
		t.Helper()
		var f audioCase
		if err := json.Unmarshal(e.Raw, &f); err != nil {
			t.Fatal(err)
		}
		if opusdec.Version() == "" && (strings.Contains(f.ID, "-original") && len(f.Then.Effects) == 3 || strings.HasSuffix(f.ID, "-opus")) {
			t.Skip("requires -tags libopus")
		}
		if strings.HasSuffix(f.ID, "-flac") {
			needFLAC(t)
		}
		v := f.Given.Env
		p := playbackwire.File(audioPorts(t, e), v["OMI_ENV_STAGE"], v["ENCRYPTION_SECRET"], func(k string) string { return v[k] })
		return synchttp.AudioFileUnit(p)
	})
}

// needFLAC skips a decode case where the test host has no ffmpeg.
func needFLAC(t *testing.T) {
	t.Helper()
	if _, err := exec.LookPath("ffmpeg"); err != nil {
		t.Skip("requires ffmpeg")
	}
}

// Python fans out independent chunk reads. Match by object and bound each
// by its recorded count. Go can reuse listed metadata and duplicate stamps.
func (f audioCase) pcmServer(t *testing.T) *httptest.Server {
	t.Helper()
	var mu sync.Mutex
	budget := map[string]int{}
	seen := map[string]bool{}
	for _, call := range f.Then.Effects {
		if call.Method != http.MethodGet {
			t.Fatalf("unexpected recorded %s", call.Method)
		}
		budget[call.Path]++
	}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mu.Lock()
		defer mu.Unlock()
		path := r.URL.EscapedPath()
		query := r.URL.Query()
		if query.Get("alt") == "media" {
			path = "/download" + path
		}
		if r.Method != http.MethodGet || budget[path] <= 0 {
			t.Errorf("unexpected provider request %s %s", r.Method, path)
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		budget[path]--
		seen[path] = true
	candidates:
		for _, row := range f.Given.Providers {
			if row.Match.Path != path && row.Lane != "audio.missing" {
				continue
			}
			for key, v := range row.Match.Query {
				if query.Get(key) != v {
					continue candidates
				}
			}
			if row.Lane == "audio.missing" && strings.HasSuffix(path, "/o") {
				break
			}
			if row.Respond.Status != 0 {
				w.WriteHeader(row.Respond.Status)
			}
			data := row.Respond.JSON
			if row.Respond.Bytes != nil {
				data = row.Respond.Bytes
			}
			if _, err := w.Write(data); err != nil {
				t.Error(err)
			}
			return
		}
		t.Errorf("no matching object or prefix %s", r.URL)
		w.WriteHeader(http.StatusBadRequest)
	}))
	t.Cleanup(func() {
		srv.Close()
		for path, n := range budget {
			if strings.HasSuffix(path, "/o") && n != 0 || strings.HasPrefix(path, "/download/") && !seen[path] {
				t.Errorf("missing storage request %s", path)
			}
		}
	})
	return srv
}
