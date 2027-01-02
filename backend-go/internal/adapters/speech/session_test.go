package speech

import (
	"net/http"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// The caller's context bounds a reserved send, and audio never leaves through an
// environment proxy.
func TestReservedClientsLeaveTheDeadlineToTheCallerAndUseNoProxy(t *testing.T) {
	t.Parallel()
	for name, client := range map[string]*http.Client{
		"modulate": NewReservedModulate("synthetic", nil).http,
		"soniox":   NewReservedSoniox("synthetic", clock.System{}, nil, &memoryStaging{}, nil).http,
	} {
		transport, ok := client.Transport.(*http.Transport)
		if client.Timeout != 0 || !ok || transport == nil || transport.Proxy != nil {
			t.Errorf("%s: timeout %v, transport %#v", name, client.Timeout, client.Transport)
		}
	}
}
