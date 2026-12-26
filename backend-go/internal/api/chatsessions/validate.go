package chatsessions

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type validationRequest struct {
	Surface    string            `json:"source_surface"`
	Generation *integer          `json:"control_generation"`
	Owner      string            `json:"owner_fence"`
	Run        string            `json:"run_id"`
	Attempt    string            `json:"attempt_id"`
	Blocks     []json.RawMessage `json:"blocks"`
}

type receipt struct {
	Accepted bool             `json:"accepted"`
	Code     string           `json:"code"`
	Blocks   []map[string]any `json:"blocks"`
}

func validationRoute(store Journal) apix.Route {
	r := route(apix.EffectPureRead, "POST", "/v1/chat-first/blocks/validate", true, decodeBlocks, func(ctx context.Context, c apix.Call, r validationRequest) (receipt, error) {
		return validateBlocks(ctx, c, r, store)
	})
	r.Policy.Auth = []apix.AuthClass{apix.AuthFirebaseUser}
	return r
}

func decodeBlocks(in apix.Input) (validationRequest, *apix.Error) {
	var r validationRequest
	if !json.Valid(in.Body) || string(in.Body) == "null" {
		_, err := bodyObject(in)
		return r, err
	}
	if !decode(in.Body, &r, true) {
		return validationRequest{}, nil
	}
	return r, nil
}

func reject(code string) receipt { return receipt{Code: code, Blocks: []map[string]any{}} }

func validateBlocks(ctx context.Context, c apix.Call, r validationRequest, store Journal) (receipt, error) {
	if r.Surface != "main_chat" || !stable(r.Owner) || r.Generation == nil || *r.Generation < 0 || !stable(r.Run) || !stable(r.Attempt) || len(r.Blocks) < 1 || len(r.Blocks) > 8 {
		return reject("invalid_request"), nil
	}
	blocks := make([]block, len(r.Blocks))
	for i, raw := range r.Blocks {
		b, ok := parseBlock(raw)
		if !ok {
			return reject("invalid_request"), nil
		}
		blocks[i] = b
	}
	if r.Owner != c.Tenant() {
		return reject("capability_unavailable"), nil
	}
	generation, available := store.Generation(ctx, c)
	if !available {
		return reject("capability_unavailable"), nil
	}
	if generation != int64(*r.Generation) {
		return reject("generation_mismatch"), nil
	}
	for _, b := range blocks {
		for _, ref := range b.refs {
			if ref.Kind == "cold_start" || !store.Available(ctx, c, ref.Kind, ref.ID) {
				return reject("entity_unavailable"), nil
			}
		}
	}
	return blockReceipt(r.Owner, generation, blocks)
}

func blockReceipt(owner string, generation int64, blocks []block) (receipt, error) {
	seen := map[string]bool{}
	out := receipt{Accepted: true, Code: "accepted"}
	for _, b := range blocks {
		raw, err := canonical(b.data)
		if err != nil {
			return receipt{}, err
		}
		sum := sha256.Sum256(fmt.Appendf(nil, "%s:%d:%s", owner, generation, raw))
		id := fmt.Sprintf("cfb_%x", sum[:12])
		if seen[id] {
			return reject("invalid_request"), nil
		}
		seen[id] = true
		var row map[string]any
		if !decode([]byte(raw), &row, false) {
			return reject("invalid_request"), nil
		}
		row["id"] = id
		out.Blocks = append(out.Blocks, row)
	}
	return out, nil
}
