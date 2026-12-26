package apidreplay

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/voiceproxystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx/redistest"
)

func TestVoiceProxy(t *testing.T) {
	const source = "uid-test-voice-proxy"
	files, err := filepath.Glob("../../internal/api/voiceproxy/testdata/slice-1/voice-proxy-*.json")
	if err != nil || len(files) < 40 {
		t.Fatalf("fixtures: %d %v", len(files), err)
	}
	rdb := redistest.Open(t, os.Getenv)
	for _, file := range files {
		t.Run(filepath.Base(file), func(t *testing.T) {
			raw, err := os.ReadFile(file)
			if err != nil {
				t.Fatal(err)
			}
			var c struct {
				Then     *outcome `json:"then"`
				ExpectGo *outcome `json:"expect_go"`
			}
			if err := json.Unmarshal(raw, &c); err != nil || c.Then == nil || c.ExpectGo != nil {
				t.Fatalf("missing Python comparison: %v", err)
			}
			raw = bytes.ReplaceAll(raw, []byte(source), []byte(caseUID))
			raw = bytes.ReplaceAll(raw, []byte(hashHex(source)), []byte(hashHex(caseUID)))
			replayOne(t, "", os.Getenv("FIRESTORE_EMULATOR_HOST"), rdb, raw, voiceUnit, nil)
		})
	}
}

func voiceUnit(t *testing.T, e env) apix.Unit {
	t.Helper()
	key := func(name string) *string {
		if value := e.Variables[name]; value != "" {
			return &value
		}
		return nil
	}
	prefs, err := voiceproxystore.NewVoicePrefs(e.Docs)
	if err != nil {
		t.Fatal(err)
	}
	releases, err := voiceproxystore.NewReleases(e.Docs, func() {})
	if err != nil {
		t.Fatal(err)
	}
	u, err := voiceproxy.Unit(voiceproxy.Ports{Voices: prefs, Releases: releases, Keys: voiceproxy.ClientKeys{Firebase: key("FIREBASE_API_KEY"), Calendar: key("GOOGLE_CALENDAR_API_KEY")}})
	if err != nil {
		t.Fatal(err)
	}
	return u
}
