package apidreplay

import (
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/voiceproxystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
)

type modelProvider struct {
	Lane  string `json:"lane"`
	Match struct {
		Method string            `json:"method"`
		Path   string            `json:"path"`
		Query  map[string]string `json:"query_contains"`
	} `json:"match"`
	Respond struct {
		Status int             `json:"status"`
		JSON   json.RawMessage `json:"json"`
	} `json:"respond"`
}

type modelEffect struct {
	Method string `json:"method"`
	Path   string `json:"path"`
	Digest string `json:"body_sha256"`
}

func TestAutoModel(t *testing.T) {
	replay(t, "testdata/auto-model", func(t *testing.T, e env) apix.Unit {
		t.Helper()
		var source *voiceproxystore.ArtificialAnalysis
		var calls atomic.Int32
		t.Cleanup(func() {
			if int(calls.Load()) != len(e.Effects) {
				t.Errorf("provider calls %d, Python %d", calls.Load(), len(e.Effects))
			}
		})
		if key := e.Variables["ARTIFICIALANALYSIS_API_KEY"]; key != "" {
			source = modelSource(t, e, key, &calls)
		}
		models, err := voiceproxystore.NewModelPick(e.Clock, source)
		if err != nil {
			t.Fatal(err)
		}
		prefs, err := voiceproxystore.NewVoicePrefs(e.Docs)
		if err != nil {
			t.Fatal(err)
		}
		releases, err := voiceproxystore.NewReleases(e.Docs, e.Clock, func() { t.Error("unexpected release scan") })
		if err != nil {
			t.Fatal(err)
		}
		unit, err := voiceproxy.Unit(voiceproxy.Ports{Voices: prefs, Releases: releases, Models: models, ApprovalA: true})
		if err != nil {
			t.Fatal(err)
		}
		return unit
	})
}

func modelSource(t *testing.T, e env, key string, calls *atomic.Int32) *voiceproxystore.ArtificialAnalysis {
	t.Helper()
	stub := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		body, err := io.ReadAll(r.Body)
		actual := modelEffect{Method: r.Method, Path: r.URL.RequestURI(), Digest: fmt.Sprintf("%x", sha256.Sum256(body))}
		if err != nil || len(e.Effects) != 1 || e.Effects[0] != actual || r.Header.Get("x-api-key") != key {
			t.Error("model request differs from Python")
			w.WriteHeader(http.StatusInternalServerError)
			return
		}
		reply := e.Providers[0].Respond
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(reply.Status)
		if _, err = w.Write(reply.JSON); err != nil {
			t.Error(err)
		}
	}))
	t.Cleanup(stub.Close)
	client, err := httpx.New(stub.URL, 0, voiceproxystore.ArtificialAnalysisTimeout, e.Clock)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(client.Close)
	source, err := voiceproxystore.NewArtificialAnalysis(true, key, client)
	if err != nil {
		t.Fatal(err)
	}
	return source
}
