package integrationsstore

import (
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"io"
	"net/url"
	"strings"
	"time"
	"unicode/utf8"

	tail "github.com/BasedHardware/omi/backend-go/internal/api/integrationstail"
	"github.com/BasedHardware/omi/backend-go/internal/gatewaypolicy/rules"
	"github.com/BasedHardware/omi/backend-go/internal/integrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const proofLife = 10 * time.Minute

// ProofMinter uses the same non-provisioning admission rules as link discovery.
func ProofMinter(docs *docstore.Store, clk clock.Clock, lookup func(string) (string, bool), random io.Reader) func(context.Context, apix.Call, tail.LinkRequest) (tail.Proof, error) {
	plans, cfg := channelConfig(clk, lookup)
	u := unit{store: &Store{docs: docs}, plans: plans, channels: cfg}
	raw, _ := lookup("OMI_MESSAGING_LINK_TARGETS")
	var targets map[string]any
	decoder := json.NewDecoder(strings.NewReader(raw))
	decoder.UseNumber()
	if !json.Valid([]byte(raw)) || decoder.Decode(&targets) != nil {
		targets = nil
	}
	return func(ctx context.Context, c apix.Call, r tail.LinkRequest) (tail.Proof, error) {
		now := clk.Now().UTC().Truncate(time.Microsecond)
		full, err := u.admit(ctx, c, r.Channel)
		if err != nil {
			return tail.Proof{}, err
		}
		target, valid := targets[r.Channel].(map[string]any)
		if !valid {
			target = nil
		}
		var address string
		if lines, ok := target["lines"]; ok && !full {
			address, err = u.store.assign(ctx, c, r.Channel, parseLines(lines, now), now)
			if err != nil {
				return tail.Proof{}, err
			}
			full = address == ""
		}
		if full {
			return tail.Proof{}, u.store.waitlist(ctx, c, r.Channel, now)
		}
		proof, err := newProof(random, r.Kind, now)
		if err != nil {
			return tail.Proof{}, err
		}
		if err = u.store.saveProof(ctx, c, r, proof, address); err != nil {
			return tail.Proof{}, err
		}
		linkFields(&proof, target, address)
		return proof, nil
	}
}

func refusal(status int, detail any) error {
	return responseError(status, "integration_rejected", detail)
}

func (u unit) admit(ctx context.Context, c apix.Call, ch string) (bool, error) {
	owner := c.Tenant()
	var full bool
	err := u.store.fenced(ctx, c, func(tx *docstore.Tx) error {
		policy := u.channels.resolve(ch, func() (map[string]any, bool) { return u.membership(tx, owner) })
		var planErr error
		state := u.channelAvailability(tx, owner, ch, policy, func() map[string]any { return u.channelSwitches(tx) }, func() (integrations.Plan, error) {
			var plan integrations.Plan
			plan, planErr = u.plans.Plan(ctx, tx, owner)
			return plan, planErr
		})
		full = false
		if planErr != nil {
			return planErr
		}
		if state.Available {
			return nil
		}
		switch *state.Reason {
		case "unavailable":
			return refusal(503, map[string]string{"reason": "seat_state_unavailable"})
		case "seat_cap":
			full = true
			return nil
		default:
			return refusal(403, "Messaging channels unavailable")
		}
	})
	return full, err
}

func (s *Store) waitlist(ctx context.Context, c apix.Call, ch string, now time.Time) error {
	ref, err := docstore.Doc("users", c.Tenant(), "channel_waitlist", ch)
	if err != nil {
		return err
	}
	if err = s.docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		return tx.Set(ref, map[string]any{"channel": ch, "updated_at": now, "expires_at": now.Add(30 * 24 * time.Hour)})
	}); err != nil {
		return err
	}
	return refusal(409, map[string]string{"reason": "seat_cap", "message": "iMessage is full — join the waitlist"})
}

func newProof(random io.Reader, kind string, now time.Time) (tail.Proof, error) {
	n := 24
	if kind == "code" {
		n = 16
	}
	b := make([]byte, n)
	if _, err := io.ReadFull(random, b); err != nil {
		return tail.Proof{}, err
	}
	value := base64.RawURLEncoding.EncodeToString(b)
	if kind == "code" {
		value = strings.ToUpper(hex.EncodeToString(b))
	}
	return tail.Proof{Proof: value, Expires: now.Add(proofLife), Kind: kind}, nil
}

func messagingKey(value string) string {
	data := rules.EncodeJSON([]any{value}, rules.JSONStyle{ASCII: true, Compact: true})
	digest := sha256.Sum256([]byte(data))
	return hex.EncodeToString(digest[:])
}

func (s *Store) saveProof(ctx context.Context, c apix.Call, r tail.LinkRequest, p tail.Proof, address string) error {
	id := messagingKey(p.Proof)
	global, err := docstore.Doc("channel_link_proofs", id)
	if err != nil {
		return err
	}
	mirror, err := docstore.Doc("users", c.Tenant(), "channel_link_proofs", id)
	if err != nil {
		return err
	}
	payload := map[string]any{"uid": c.Tenant(), "channel": r.Channel, "provider": r.Provider, "kind": r.Kind, "expires_at": p.Expires}
	if address != "" {
		payload["line"] = address
	}
	return s.docs.Fenced(ctx, c, c.Tenant(), func(tx *docstore.Tx) error {
		if createErr := tx.Create(global, payload); createErr != nil {
			return createErr
		}
		return tx.Set(mirror, map[string]any{"expires_at": p.Expires})
	})
}

func linkFields(p *tail.Proof, target map[string]any, address string) {
	if address == "" {
		if value, ok := target["address"].(string); ok {
			address = strings.TrimSpace(value)
		}
	}
	if address != "" {
		p.Address = &address
	}
	template, valid := target["deep_link_template"].(string)
	if !valid || !strings.Contains(template, "{proof}") || strings.Contains(template, " ") || utf8.RuneCountInString(template) > 300 {
		return
	}
	link := strings.ReplaceAll(template, "{proof}", url.QueryEscape(p.Proof))
	if address != "" {
		link = strings.ReplaceAll(link, "{address}", strings.ReplaceAll(url.QueryEscape(address), "+", "%20"))
	}
	p.Link = &link
}
