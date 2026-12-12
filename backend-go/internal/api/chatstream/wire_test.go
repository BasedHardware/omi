package chatstream

import (
	"context"
	"encoding/base64"
	"errors"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

func TestDeviceFrame(t *testing.T) {
	var w buffer
	s := stream{check: t.Context().Err, w: &w}
	c := ToolCall{Name: "find", Arguments: []byte(`{"q":"hé:x,y","config":{},"omit":null,"n":2}`)}
	if s.dispatch(nil, c)("id") == nil || w.Len() != 0 {
		t.Fatal("undeclared device tool")
	}
	send := s.dispatch([]string{"find"}, c)
	if err := send("id"); err != nil {
		t.Fatal(err)
	}
	raw := `{"call_id": "id", "tool": "find", "arguments": {"q": "h\u00e9:x,y", "n": 2}}`
	if w.String() != "tool: "+base64.StdEncoding.EncodeToString([]byte(raw))+"\n\n" || send("id") == nil {
		t.Fatalf("unexpected frame %q", w.String())
	}
}

type broken struct{ buffer }

func (*broken) Flush() error { return errors.New("disconnected") }

func TestFailedFlushStopsGeneration(t *testing.T) {
	ctx := t.Context()
	c := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	r := make(replies, 1)
	p := ports(func(context.Context, apix.Call, Turn, func(Delta) error) (Completion, error) {
		t.Fatal("gateway started after disconnect")
		return Completion{}, nil
	}, r)
	err := p.mobile(ctx, c, Turn{}, &stream{check: ctx.Err, w: &broken{}})
	if err == nil || len(r) != 0 {
		t.Fatal("ignored flush failure")
	}
}

func TestDesktopFailure(t *testing.T) {
	ctx := t.Context()
	c := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	var w buffer
	p := ports(func(context.Context, apix.Call, Turn, func(Delta) error) (Completion, error) {
		return Completion{}, errors.New("private detail")
	}, make(replies, 1))
	err := p.desktop(ctx, c, Turn{Desktop: &DesktopRequest{Model: "demo"}}, &stream{check: ctx.Err, w: &w})
	if err == nil || strings.Contains(w.String(), "private detail") || !strings.HasSuffix(w.String(), `data: {"error":{"message":"Upstream provider error","type":"server_error","code":502}}`+"\n\ndata: [DONE]\n\n") {
		t.Fatal(w.String())
	}
}
