package convwrite

import (
	"context"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

type liveReader struct {
	Reader
	beta, refresh bool
}

func (r *liveReader) Live(_ context.Context, _ apix.Call, beta, refresh bool) (bool, map[string]any, error) {
	r.beta, r.refresh = beta, refresh
	at := time.Unix(100, 0).UTC()
	return true, map[string]any{
		"id": "card", "created_at": at, "started_at": at, "finished_at": at,
		"v3_recording_ids": []any{"source"}, "early_overview": "Draft",
		"structured": map[string]any{"title": "Trip", "overview": "Notes"},
	}, nil
}

func TestLivePreviewSkipsAdmission(t *testing.T) {
	r := &liveReader{}
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Tenant: "owner"}})
	seen := 0
	for _, route := range Actions(r).Routes {
		if route.Pattern != "/v1/conversations/live" && route.Pattern != "/v1/conversations/live/preview" {
			continue
		}
		refresh := route.Pattern == "/v1/conversations/live"
		if !refresh && (route.Policy.AuthActivity != apix.AuthReadOnly || route.Policy.Effect != apix.EffectPureRead) {
			t.Fatal("preview writes")
		}
		out, err := route.Handle(t.Context(), c, apix.Input{Header: func(string) string { return "beta" }})
		if err != nil || r.refresh != refresh || r.beta != refresh {
			t.Fatal("unexpected admission", err)
		}
		body, bodyOK := out.Body.(map[string]any)
		card, cardOK := body["conversation"].(map[string]any)
		fields, fieldsOK := card["structured"].(map[string]any)
		ids, idsOK := card["v3_recording_ids"].([]string)
		if !bodyOK || !cardOK || !fieldsOK || !idsOK || fields["overview"] != "Draft" || card["finished_at"] != "1970-01-01T00:01:40Z" || len(ids) != 1 {
			t.Fatal("wrong card")
		}
		seen++
	}
	if seen != 2 {
		t.Fatal("missing route")
	}
}
