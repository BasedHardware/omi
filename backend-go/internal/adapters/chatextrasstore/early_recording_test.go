package chatextrasstore

import (
	"maps"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
)

func TestLinksSkipAnEarlyRecording(t *testing.T) {
	a := setup(t, false)
	c := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthFirebaseUser, Tenant: a.uid}})
	for kind, stored := range map[string]row{
		"capture":      {"source": "omi"},
		"conversation": {"source": "desktop", "status": "completed", "external_data": row{"conversation_role": "meeting"}},
	} {
		for name, tc := range map[string]struct {
			mark row
			want bool
		}{
			"plain":  {nil, true},
			"marked": {row{"pre_pairing_quarantined": true}, false},
			"reason": {row{"home_hidden_reason": "pre_account_untrusted_capture"}, false},
		} {
			data := maps.Clone(stored)
			maps.Copy(data, tc.mark)
			id := kind + "-" + name
			a.put(t, "/conversations/"+id, data)
			if got, err := a.store.Available(t.Context(), c, kind, id); err != nil || got != tc.want {
				t.Errorf("%s: %v, %v, want %v", id, got, err, tc.want)
			}
		}
	}
}
