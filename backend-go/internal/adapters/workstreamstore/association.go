package workstreamstore

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/json"
	"errors"
	"io"
	"math/big"
	"net"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/workstreams"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

const associationFamily = "workstream-association-v1"

// AssociationIndex uses the embeddings gateway and the resolved Pinecone
// data-plane host. Clients supply authentication. A nil index is the default.
type AssociationIndex struct {
	Gateway, Pinecone               *http.Client
	GatewayURL, IndexURL, IndexName string
}

func (s Intents) refreshIndex(ctx context.Context, c apix.Call, id string, gen int64, stream workstreams.Workstream) {
	if s.Index == nil || stream.ID == "" || stream.ID != id || stream.Status != "open" || !s.indexAllowed(ctx, c) {
		return
	}
	text := strings.TrimSpace("Objective: " + strings.TrimSpace(stream.Objective) + "\nCurrent state: " + strings.TrimSpace(stream.Summary))
	values := s.embed(ctx, strings.ReplaceAll(text, "\x00", ""))
	if len(values) == 0 {
		return
	}
	uid := c.Tenant()
	key := uid + ":workstream:" + strconv.FormatInt(gen, 10) + ":" + id
	ticket, err := s.admitIndex(ctx, c, key)
	if err != nil {
		return
	}
	if !s.indexAllowed(ctx, c) {
		s.finishIndex(ctx, c, ticket, false, 0, false)
		return
	}
	vector := map[string]any{
		"id": key, "values": values,
		"metadata": map[string]any{"uid": uid, "workstream_id": id, "status": "open", "account_generation": gen, "schema_version": 1},
	}
	lsn, known, accepted := s.Index.upsert(ctx, ticket.namespace, vector)
	s.finishIndex(ctx, c, ticket, !accepted, lsn, known)
}

func (s Intents) embed(ctx context.Context, text string) []float64 {
	ctx, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	// The gateway truncates at 8191 tokens. For short inputs the UTF-8
	// byte count alone proves that truncation cannot occur.
	if len(text) > 8191 {
		return nil
	}
	body, err := json.Marshal(map[string]any{"model": "omi:auto:openai-embeddings", "input": []string{text}})
	if err != nil {
		return nil
	}
	var connects, statuses int
	for {
		req, e := http.NewRequestWithContext(ctx, http.MethodPost, s.Index.GatewayURL+"/v1/embeddings", bytes.NewReader(body))
		if e != nil {
			return nil
		}
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("X-Omi-Service-Caller", "backend")
		req.Header.Set("X-Omi-LLM-Feature", "openai_embeddings")
		status, values, dialFailed := s.Index.embeddingRequest(req)
		// The gateway budgets connection and HTTP retries independently.
		attempt, base := statuses, 50*time.Millisecond
		switch {
		case dialFailed:
			attempt, base = connects, 375*time.Millisecond
			connects++
		case status == 502 || status == 503 || status == 504:
			statuses++
		default:
			return values
		}
		if attempt >= 2 {
			return nil
		}
		jitter, err := rand.Int(rand.Reader, big.NewInt(int64(base)))
		if err != nil {
			return nil
		}
		delay := (base + time.Duration(jitter.Int64())) << attempt
		select {
		case <-ctx.Done():
			return nil
		case <-s.clock.After(delay):
		}
	}
}

func (a *AssociationIndex) embeddingRequest(req *http.Request) (int, []float64, bool) {
	resp, err := a.Gateway.Do(req)
	if err != nil {
		op, ok := errors.AsType[*net.OpError](err)
		return 0, nil, ok && op.Op == "dial"
	}
	raw, readErr := io.ReadAll(io.LimitReader(resp.Body, 1<<20))
	closeErr := resp.Body.Close()
	if readErr != nil || closeErr != nil || resp.StatusCode/100 != 2 {
		return resp.StatusCode, nil, false
	}
	var result struct {
		Data []struct {
			Embedding []float64 `json:"embedding"`
		} `json:"data"`
	}
	if err = json.Unmarshal(raw, &result); err != nil || len(result.Data) == 0 {
		return 0, nil, false
	}
	return resp.StatusCode, result.Data[0].Embedding, false
}

func (a *AssociationIndex) upsert(ctx context.Context, namespace string, vector map[string]any) (lsn int64, known, accepted bool) {
	body, err := json.Marshal(map[string]any{"namespace": namespace, "vectors": []any{vector}})
	if err != nil {
		return 0, false, false
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, a.IndexURL+"/vectors/upsert", bytes.NewReader(body))
	if err != nil {
		return 0, false, false
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Pinecone-API-Version", "2025-04")
	resp, err := a.Pinecone.Do(req)
	if err != nil {
		return 0, false, false
	}
	raw, readErr := io.ReadAll(io.LimitReader(resp.Body, 1<<20))
	closeErr := resp.Body.Close()
	var result struct {
		Count int `json:"upsertedCount"`
	}
	if readErr != nil || closeErr != nil || resp.StatusCode/100 != 2 || json.Unmarshal(raw, &result) != nil {
		return 0, false, false
	}
	header := resp.Header.Get("X-Pinecone-Request-LSN")
	if header == "" {
		return 0, false, true
	}
	lsn, err = strconv.ParseInt(header, 10, 64)
	return lsn, err == nil, err == nil
}
