package voiceproxystore_test

import (
	"context"
	"net/http/httptest"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/voiceproxystore"
	"github.com/BasedHardware/omi/backend-go/internal/api/voiceproxy"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

const testUID = "uid-test-voice-proxy"

type expectedWire struct {
	Status  int               `json:"status"`
	Body    string            `json:"body"`
	Headers map[string]string `json:"headers"`
}

func checkWire(t *testing.T, res *httptest.ResponseRecorder, expected expectedWire) {
	t.Helper()
	if res.Code != expected.Status || res.Body.String() != expected.Body {
		t.Errorf("response = %d %q, want %d %q", res.Code, res.Body.String(), expected.Status, expected.Body)
	}
	for key, value := range expected.Headers {
		if got := res.Header().Get(key); got != value {
			t.Errorf("%s = %q, want %q", key, got, value)
		}
	}
}

func makePorts(t *testing.T, data, customer *docstore.Store, rejected func()) voiceproxy.Ports {
	t.Helper()
	voices, err := voiceproxystore.NewVoicePrefs(data)
	if err != nil {
		t.Fatal(err)
	}
	releases, err := voiceproxystore.NewReleases(customer, rejected)
	if err != nil {
		t.Fatal(err)
	}
	return voiceproxy.Ports{Voices: voices, Releases: releases}
}

type emulatorGate struct{ docs *docstore.Store }

func (g emulatorGate) Status(ctx context.Context, tenant string) (apix.Marker, error) {
	fields, err := g.docs.ReadDeletionMarker(ctx, tenant)
	return apix.Marker{Exists: fields != nil, Status: fields["wipe_status"]}, err
}

func mount(t *testing.T, ports voiceproxy.Ports, gate apix.Gate, c clock.Clock) *apitest.Kit {
	t.Helper()
	unit, err := voiceproxy.Unit(ports)
	if err != nil {
		t.Fatal(err)
	}
	return apitest.Open(t, unit, apitest.Deps{ActivityHook: apitest.IgnoreActivity, Gate: gate, Limiter: apitest.Unlimited{}, Clock: c})
}

func seed(t *testing.T, b docstoretest.Bench, path string, fields map[string]any) {
	t.Helper()
	if _, err := b.Raw.Doc(path).Set(t.Context(), fields); err != nil {
		t.Fatal(err)
	}
}

func assertUser(t *testing.T, b docstoretest.Bench, uid string, expected map[string]string) {
	t.Helper()
	snap, err := b.Raw.Doc("users/" + uid).Get(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	actual := snap.Data()
	if len(actual) != len(expected) {
		t.Errorf("user fields = %v, want %v", actual, expected)
	}
	for key, value := range expected {
		if actual[key] != value {
			t.Errorf("user %s = %v, want %v", key, actual[key], value)
		}
	}
}
