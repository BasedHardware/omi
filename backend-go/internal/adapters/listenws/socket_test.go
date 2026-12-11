package listenws

import (
	"io"
	"testing"

	"github.com/gorilla/websocket"

	"github.com/BasedHardware/omi/backend-go/internal/stream/listen/rules"
)

func TestPeerReportsEmptyClose(t *testing.T) {
	t.Parallel()
	got := parseClose(&websocket.CloseError{Code: websocket.CloseNoStatusReceived})
	if got.Ending != rules.EndedEmpty || got.Code != 0 {
		t.Fatalf("empty close read as %#v", got)
	}
	if got := parseClose(io.EOF); got.Ending != rules.EndedDropped {
		t.Fatalf("EOF read as %#v", got)
	}
}
