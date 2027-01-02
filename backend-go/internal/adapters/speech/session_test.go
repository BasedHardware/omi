package speech

import (
	"net/http"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// The caller's context bounds a reserved send, and audio never leaves through an
// environment proxy. Reserved Modulate waits synchronously for Velma batch
// transcription headers under the caller's deadline instead of a 60 s cap.
func TestReservedClientsLeaveTheDeadlineToTheCallerAndUseNoProxy(t *testing.T) {
	t.Parallel()
	cases := []struct {
		name              string
		client            *http.Client
		wantHeaderTimeout time.Duration
	}{
		{name: "modulate", client: NewReservedModulate("synthetic", nil).http, wantHeaderTimeout: 0},
		{name: "soniox", client: NewReservedSoniox("synthetic", clock.System{}, nil, &memoryStaging{}, nil).http, wantHeaderTimeout: 60 * time.Second},
	}
	for _, tc := range cases {
		transport, ok := tc.client.Transport.(*http.Transport)
		if tc.client.Timeout != 0 || !ok || transport == nil || transport.Proxy != nil {
			t.Errorf("%s: timeout %v, transport %#v", tc.name, tc.client.Timeout, tc.client.Transport)
			continue
		}
		if transport.ResponseHeaderTimeout != tc.wantHeaderTimeout {
			t.Errorf("%s: ResponseHeaderTimeout %v, want %v", tc.name, transport.ResponseHeaderTimeout, tc.wantHeaderTimeout)
		}
	}
}
