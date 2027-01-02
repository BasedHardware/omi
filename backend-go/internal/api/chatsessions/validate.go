package chatsessions

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"fmt"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type validationRequest struct {
	platform, version string
	Surface           string            `json:"source_surface"`
	Generation        *integer          `json:"control_generation"`
	Owner             string            `json:"owner_fence"`
	Run               string            `json:"run_id"`
	Attempt           string            `json:"attempt_id"`
	Blocks            []json.RawMessage `json:"blocks"`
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
	r.Policy.MaxBodyBytes = validationBodyBytes
	r.Policy.Headers = []string{"X-App-Platform", "X-App-Version"}
	return r
}

func decodeBlocks(in apix.Input) (validationRequest, *apix.Error) {
	var r validationRequest
	if !json.Valid(in.Body) || string(in.Body) == "null" {
		_, err := bodyObject(in)
		return r, err
	}
	var input any
	if !decode(in.Body, &input, false) || !exactKeys(input) || !decode(in.Body, &r, true) {
		return validationRequest{}, nil
	}
	r.platform, r.version = in.Header("X-App-Platform"), in.Header("X-App-Version")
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
	generation := int64(*r.Generation)
	var refs []Subject
	for _, b := range blocks {
		refs = append(refs, b.refs...)
	}
	code, err := store.CheckBlocks(ctx, c, generation, refs, r.platform, r.version)
	if err != nil {
		return receipt{}, err
	}
	if code != "" {
		return reject(code), nil
	}
	return blockReceipt(r.Owner, generation, blocks)
}

func blockReceipt(owner string, generation int64, blocks []block) (receipt, error) {
	seen := map[string]bool{}
	out := receipt{Accepted: true, Code: "accepted"}
	for _, b := range blocks {
		raw, err := CanonicalJSON(b.data)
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
		if !decode(raw, &row, false) {
			return reject("invalid_request"), nil
		}
		row["id"] = id
		out.Blocks = append(out.Blocks, row)
	}
	return out, nil
}
