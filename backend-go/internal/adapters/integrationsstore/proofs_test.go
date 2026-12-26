package integrationsstore_test

import (
	"crypto/rand"
	"errors"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/integrationsstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore/docstoretest"
)

func TestProofLineContention(t *testing.T) {
	bench := docstoretest.Open(t)
	env := map[string]string{
		"OMI_MESSAGING_CHANNEL_POLICY": `{"imessage":{"enabled":true,"cohort":"*","seat_cap":"off"}}`,
		"OMI_MESSAGING_LINK_TARGETS":   `{"imessage":{"lines":[{"address":"+1555","max_users":1,"new_per_day":1}]}}`,
	}
	now := &clock.Fixed{T: time.Date(2026, 1, 2, 3, 4, 5, 0, time.UTC)}
	mint := integrationsstore.ProofMinter(bench.Store, now, func(key string) (string, bool) { v, ok := env[key]; return v, ok }, rand.Reader)
	type attempt struct {
		owner string
		proof integrationstail.Proof
		err   error
	}
	request := integrationstail.LinkRequest{Channel: "imessage", Provider: "local", Kind: "token"}
	start := make(chan struct{})
	results := make(chan attempt, 2)
	for _, owner := range []string{"first", "second"} {
		seedDoc(t, bench, "users/"+owner, map[string]any{"subscription": map[string]any{"plan": "operator", "status": "active", "current_period_end": 2000000000}})
		go func() {
			<-start
			proof, err := mint(t.Context(), apitest.CallForTest(t, owner), request)
			results <- attempt{owner, proof, err}
		}()
	}
	close(start)
	winner, other := <-results, <-results
	if winner.err != nil {
		winner, other = other, winner
	}
	if winner.err != nil || winner.proof.Address == nil || *winner.proof.Address != "+1555" {
		t.Fatalf("no placement: %v", winner.err)
	}
	var refused *apix.Error
	if !errors.As(other.err, &refused) || refused.Status != 409 {
		t.Fatalf("want waitlist, got %v", other.err)
	}
	for _, path := range []string{"users/" + winner.owner + "/channel_lines/imessage", "users/" + other.owner + "/channel_waitlist/imessage"} {
		if _, err := bench.Raw.Doc(path).Get(t.Context()); err != nil {
			t.Fatalf("%s: %v", path, err)
		}
	}
	proofs, e := bench.Raw.Collection("channel_link_proofs").Documents(t.Context()).GetAll()
	if e != nil || len(proofs) != 1 || proofs[0].Data()["uid"] != winner.owner {
		t.Fatalf("stored %d proofs for one placement: %v", len(proofs), e)
	}
	if _, e = bench.Raw.Doc("users/" + winner.owner + "/channel_link_proofs/" + proofs[0].Ref.ID).Get(t.Context()); e != nil {
		t.Fatalf("winning mirror: %v", e)
	}
	again, err := mint(t.Context(), apitest.CallForTest(t, winner.owner), request)
	if err != nil || again.Address == nil || *again.Address != "+1555" || again.Proof == winner.proof.Proof {
		t.Fatalf("repeat placement: %v", err)
	}
	now.T = winner.proof.Expires
	expired, err := mint(t.Context(), apitest.CallForTest(t, other.owner), request)
	if err != nil || expired.Address == nil || *expired.Address != "+1555" {
		t.Fatalf("expired hold: %v", err)
	}
}
