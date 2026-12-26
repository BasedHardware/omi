package main

import (
	"context"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/pushdrecord"
	"github.com/BasedHardware/omi/backend-go/internal/pushd"
)

// nopPort satisfies every custody port and does nothing.
type nopPort struct{}

func (nopPort) Append(pushd.CustodyRun) ([]pushd.SealedWindow, error) { return nil, nil }
func (nopPort) Cut() (pushd.SealedWindow, bool, error)                { return pushd.SealedWindow{}, false, nil }
func (nopPort) Bytes() int                                            { return 0 }
func (nopPort) Commit(context.Context, string, bool, pushd.SealedWindow) (pushd.Receipt, error) {
	return pushd.Receipt{}, nil
}
func (nopPort) Begin(context.Context, string, string, string) (bool, bool, error) {
	return false, false, nil
}
func (nopPort) Renew(context.Context, string, string, string) (bool, error) { return false, nil }
func (nopPort) Clear(context.Context, string, string, string) error         { return nil }
func (nopPort) Seal(context.Context, string, string) (sealOutcome, pushdrecord.Projection, error) {
	return "", pushdrecord.Projection{}, nil
}
func (nopPort) MarkFailed(context.Context, string, string) error              { return nil }
func (nopPort) Abandon(context.Context, string, string, string) (bool, error) { return false, nil }
func (nopPort) Mark(context.Context, string, []string) error                  { return nil }
func (nopPort) Lease(string) tokenLease                                       { return tokenLease{} }

// A binary builds a custody session only when every lane's port is present: any one missing
// leaves custody incomplete, and serve refused.
func TestCustodyPortsAreCompleteOnlyWithEveryPort(t *testing.T) {
	t.Parallel()
	windows := newWindowBuffer(func(int, string, bool, bool) windowBuffer { return nopPort{} })
	all := custodyPorts{writer: nopPort{}, windows: windows, tokens: nopPort{}, debt: nopPort{}}
	if !all.complete() {
		t.Fatal("every port present must be complete")
	}
	for name, drop := range map[string]func(*custodyPorts){
		"writer":  func(p *custodyPorts) { p.writer = nil },
		"windows": func(p *custodyPorts) { p.windows = nil },
		"tokens":  func(p *custodyPorts) { p.tokens = nil },
		"debt":    func(p *custodyPorts) { p.debt = nil },
	} {
		p := all
		drop(&p)
		if p.complete() {
			t.Fatalf("custody without %s must be incomplete", name)
		}
	}
	// A binary without PUSHD_CUSTODY=live has no custody ports (wiring.go), and serve refuses it.
	if (custodyPorts{}).complete() {
		t.Fatal("no custody ports must be incomplete")
	}
	_, err := readConfig(liveEnv(map[string]string{"PUSHD_MODE": "serve", "PUSHD_DEV_WEBHOOKS": "live", "PUSHD_FCM": "live"}))
	if err == nil || !strings.Contains(err.Error(), "PUSHD_CUSTODY=live") {
		t.Fatalf("serve without custody ports: %v", err)
	}
}

func (nopPort) WaitForProjection(context.Context, string, string, float64) (bool, error) {
	return false, nil
}

func (nopPort) Conflicts(pushd.Audio, int) bool { return false }
