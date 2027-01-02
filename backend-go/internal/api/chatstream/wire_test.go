package chatstream

import (
	"context"
	"errors"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

func TestDesktopFailure(t *testing.T) {
	ctx := t.Context()
	c := apixtest.NewCall(ctx, t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	var w buffer
	p := ports(func(context.Context, apix.Call, Turn, func(Delta) error) (Completion, error) {
		return Completion{}, errors.New("private detail")
	})
	err := p.desktop(ctx, c, Turn{Desktop: &DesktopRequest{Model: "demo"}}, &stream{check: ctx.Err, w: &w})
	if err == nil || strings.Contains(w.String(), "private detail") || !strings.HasSuffix(w.String(), `data: {"error":{"message":"Upstream provider error","type":"server_error","code":502}}`+"\n\ndata: [DONE]\n\n") {
		t.Fatal(w.String())
	}
}
