package main

import (
	"bufio"
	"context"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func selectionServer(t *testing.T) *apix.Server {
	t.Helper()
	cfg := apix.Config{MaxSeries: registrySeriesBudget, LogSalt: []byte("selection-test-salt"), Timeouts: apix.DefaultTimeouts()}
	s, err := apix.New(cfg, nil, apitest.OpenGate{}, apitest.Unlimited{}, prometheus.NewRegistry(), clock.System{}, slog.New(slog.DiscardHandler))
	if err != nil {
		t.Fatal(err)
	}
	return s
}

func sample(name string, mode SelectionMode, effect apix.Effect, built *int) UnitDescriptor {
	route := apix.Route{Method: http.MethodGet, Pattern: "/sample/" + name, Policy: apix.Policy{
		Effect: effect, Auth: []apix.AuthClass{apix.AuthNone}, Deletion: apix.GateNone, RateLimit: apix.NoRateLimit(),
		Timeout: apix.TimeoutDefault, MaxBodyBytes: apix.BodyNone, Surface: apix.SurfaceFirstPartyApp, DataDomain: apix.DomainConversations,
	}}
	return UnitDescriptor{
		Mode:        mode,
		Declaration: apix.Unit{Name: name, Reasons: []apix.Reason{"sample_missing"}, Routes: []apix.Route{route}},
		Build: func(*batch) (map[RouteKey]Binding, error) {
			(*built)++
			handle := func(context.Context, apix.Call, apix.Input) (apix.Output, error) {
				return apix.Output{Status: http.StatusNoContent}, nil
			}
			return map[RouteKey]Binding{{route.Method, route.Pattern}: {Handle: handle}}, nil
		},
	}
}

func TestPositiveSelection(t *testing.T) {
	var reads, writes, unused int
	reg := registry{
		sample("read", ModeReadOnly, apix.EffectPureRead, &reads),
		sample("activity", ModeFull, apix.EffectMutation, &writes),
		sample("unused", ModeReadOnly, apix.EffectPureRead, &unused),
	}
	checkRegistry(t, reg)
	s := selectionServer(t)
	if err := reg.mount(&batch{}, s, ModeReadOnly, []string{"read"}, nil); err != nil {
		t.Fatal(err)
	}
	for path, want := range map[string]int{"read": 204, "activity": 404, "unused": 404} {
		w := httptest.NewRecorder()
		s.Handler().ServeHTTP(w, httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/sample/"+path, http.NoBody))
		if w.Code != want {
			t.Errorf("%s: got %d, want %d", path, w.Code, want)
		}
	}
	if reads != 1 || writes != 0 || unused != 0 {
		t.Fatalf("read=%d write=%d unused=%d", reads, writes, unused)
	}
	if err := reg.mount(&batch{}, selectionServer(t), ModeFull, []string{"read", "activity"}, nil); err != nil {
		t.Fatal(err)
	}
	if reads != 2 || writes != 1 || unused != 0 {
		t.Fatalf("read=%d write=%d unused=%d", reads, writes, unused)
	}
}

func TestRejectBeforeConstruction(t *testing.T) {
	var builds int
	read := sample("read", ModeReadOnly, apix.EffectPureRead, &builds)
	duplicate := sample("other", ModeReadOnly, apix.EffectPureRead, &builds)
	duplicate.Declaration.Routes[0].Pattern = "/sample/read"
	reg := registry{read, duplicate,
		sample("write", ModeFull, apix.EffectMutation, &builds),
		sample("full", ModeFull, apix.EffectPureRead, &builds),
		sample("implicit", ModeReadOnly, apix.EffectMutation, &builds),
		sample("cache", ModeReadOnly, apix.EffectReadWithCache, &builds),
		sample("legacy", ModeReadOnly, apix.EffectUnclassified, &builds),
		sample("invalid", ModeReadOnly, apix.Effect(255), &builds),
		sample("unsupported", SelectionMode(99), apix.EffectPureRead, &builds)}
	for _, name := range []string{"unknown", "*", "read", "write", "full", "implicit", "cache", "legacy", "invalid", "unsupported", "other"} {
		if err := reg.mount(&batch{}, selectionServer(t), ModeReadOnly, []string{"read", name}, nil); err == nil {
			t.Errorf("accepted %s", name)
		}
	}
	for _, mode := range []SelectionMode{0, 99} {
		if err := reg.mount(&batch{}, selectionServer(t), mode, []string{"read"}, nil); err == nil {
			t.Errorf("accepted mode %d", mode)
		}
	}
	for _, names := range [][]string{nil, {"legacy"}, {"unsupported"}, {"invalid"}} {
		if err := reg.mount(&batch{}, selectionServer(t), ModeFull, names, nil); err == nil {
			t.Errorf("accepted %v", names)
		}
	}
	if builds != 0 {
		t.Fatalf("constructed %d dependencies", builds)
	}
}

func TestRejectDeclarationDrift(t *testing.T) {
	var builds int
	d := sample("read", ModeReadOnly, apix.EffectPureRead, &builds)
	d.Declaration.Routes[0].Pattern = "/different"
	if err := (registry{d}).mount(&batch{}, selectionServer(t), ModeReadOnly, []string{"read"}, nil); err == nil || builds != 1 {
		t.Fatalf("drift: builds=%d err=%v", builds, err)
	}
}

func TestRegistryStartup(t *testing.T) {
	var reads, legacy, unused int
	reg := registry{
		sample("read", ModeReadOnly, apix.EffectPureRead, &reads),
		sample("legacy", ModeFull, apix.EffectUnclassified, &legacy),
		sample("unused", ModeReadOnly, apix.EffectPureRead, &unused),
	}
	checkRegistry(t, reg)
	for _, tc := range []struct {
		mode, names  string
		legacyStatus int
	}{
		{"read-only", "read", http.StatusNotFound},
		{"all", "read,legacy", http.StatusNoContent},
	} {
		t.Run(tc.mode, func(t *testing.T) {
			ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
			defer cancel()
			reader, writer := io.Pipe()
			done := make(chan error, 1)
			go func() {
				err := run(ctx, []string{"--mode=" + tc.mode, "--allowlist=" + tc.names, "--listen=127.0.0.1:0", "--ops-listen=127.0.0.1:0"}, writer, reg)
				done <- errors.Join(err, writer.Close())
			}()
			defer func() {
				cancel()
				if err := errors.Join(reader.Close(), <-done); err != nil {
					t.Error(err)
				}
			}()
			scanner := bufio.NewScanner(reader)
			if !scanner.Scan() {
				t.Fatalf("no listener address: %v", scanner.Err())
			}
			base := "http://" + scanner.Text()
			client := &http.Client{Timeout: 3 * time.Second}
			defer client.CloseIdleConnections()
			apidRequest(t, client, http.MethodGet, base+"/sample/read", "", http.StatusNoContent)
			apidRequest(t, client, http.MethodGet, base+"/sample/legacy", "", tc.legacyStatus)
			apidRequest(t, client, http.MethodGet, base+"/sample/unused", "", http.StatusNotFound)
		})
	}
	ctx, cancel := context.WithTimeout(t.Context(), 3*time.Second)
	defer cancel()
	if err := run(ctx, []string{"--mode=read-only", "--allowlist=read,legacy", "--listen=127.0.0.1:0", "--ops-listen=127.0.0.1:0"}, io.Discard, reg); err == nil {
		t.Error("read-only startup accepted legacy unit")
	}
	if reads != 2 || legacy != 1 || unused != 0 {
		t.Fatalf("read=%d legacy=%d unused=%d", reads, legacy, unused)
	}
}
