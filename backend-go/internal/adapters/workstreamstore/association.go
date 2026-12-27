package workstreamstore

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

const associationFamily = "workstream-association-v1"

// AssociationIndex uses authenticated clients for embeddings and Pinecone.
type AssociationIndex struct {
	Gateway, Direct, Pinecone                  *http.Client
	GatewayURL, DirectURL, IndexURL, IndexName string
	NewOwnerFamilies, NewOwnerCutoff           string
	APIKey                                     string
}

// RefreshIndex reconciles the latest projection after a fresh receipt.
func (s Intents) RefreshIndex(ctx context.Context, c apix.Call, id string, gen int64) {
	if s.Index == nil {
		return
	}
	uid := c.Tenant()
	// Only hydrate content here. Each provider call requires separate fenced
	// authorization below, including admission for a missing stream.
	var row map[string]any
	_, err := s.docs.ReadGuarded(ctx, c, uid, workstreamCollection, id, &row)
	if err != nil {
		return
	}
	generation := intentGeneration(row)
	stream, err := storedWorkstream(row)
	remove := err != nil || generation != gen || stream.Status != "open"
	var values []float64
	if !remove {
		if stream.ID != id || !s.indexAllowed(ctx, c) {
			return
		}
		text := strings.TrimSpace("Objective: " + strings.TrimSpace(stream.Objective) + "\nCurrent state: " + strings.TrimSpace(stream.Summary))
		values = s.embed(ctx, text)
		if len(values) == 0 {
			return
		}
	}
	key := uid + ":workstream:" + strconv.FormatInt(gen, 10) + ":" + id
	ticket, err := s.admitIndex(ctx, c, key, remove)
	if err != nil {
		return
	}
	if remove {
		s.deleteVectors(ctx, c, ticket, key)
		return
	}
	if !s.indexAllowed(ctx, c) {
		s.finishIndex(ctx, c, ticket, false, 0, false)
		return
	}
	vector := map[string]any{"id": key, "values": embeddingNumbers(values), "metadata": map[string]any{"uid": uid, "workstream_id": id, "status": "open", "account_generation": gen, "schema_version": 1}}
	lsn, known, ok := s.Index.request(ctx, "/vectors/upsert", map[string]any{"namespace": ticket.namespace, "vectors": []any{vector}}, nil)
	s.finishIndex(ctx, c, ticket, !ok, lsn, known)
}

func (s Intents) deleteVectors(ctx context.Context, c apix.Call, t indexTicket, key string) {
	other := associationFamily
	if t.namespace == associationFamily {
		other = partitionNamespace(c.Tenant())
	}
	targets := []string{t.namespace, other}
	for _, ns := range targets {
		query := url.Values{"namespace": {ns}, "ids": {key}}
		var result struct {
			Vectors map[string]struct{ Metadata map[string]any }
		}
		_, _, ok := s.Index.request(ctx, "/vectors/fetch?"+query.Encode(), nil, &result)
		for _, record := range result.Vectors {
			if record.Metadata["uid"] != c.Tenant() {
				ok = false
			}
		}
		if !ok || result.Vectors == nil {
			s.finishIndex(ctx, c, t, false, 0, false)
			return
		}
	}
	var lsn int64
	var known bool
	for i, ns := range targets {
		n, k, ok := s.Index.request(ctx, "/vectors/delete", map[string]any{"ids": []string{key}, "namespace": ns}, nil)
		if !ok {
			s.finishIndex(ctx, c, t, true, 0, false)
			return
		}
		if i == 0 {
			lsn, known = n, k
		}
	}
	s.finishIndex(ctx, c, t, false, lsn, known)
}

func (a *AssociationIndex) request(ctx context.Context, path string, body, result any) (int64, bool, bool) {
	var raw []byte
	method := http.MethodGet
	if body != nil {
		var err error
		raw, err = json.Marshal(body)
		if err != nil {
			return 0, false, false
		}
		method = http.MethodPost
	}
	req, err := http.NewRequestWithContext(ctx, method, a.IndexURL+path, bytes.NewReader(raw))
	if err != nil {
		return 0, false, false
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Pinecone-API-Version", "2025-04")
	if a.APIKey != "" {
		req.Header.Set("Api-Key", a.APIKey)
	}
	resp, err := a.Pinecone.Do(req)
	if err != nil {
		return 0, false, false
	}
	raw, err = io.ReadAll(io.LimitReader(resp.Body, 1<<20))
	closeErr := resp.Body.Close()
	if err != nil || closeErr != nil {
		return 0, false, false
	}
	if path == "/vectors/delete" && resp.StatusCode == http.StatusNotFound {
		var problem struct {
			Code    int    `json:"code"`
			Message string `json:"message"`
		}
		if json.Unmarshal(raw, &problem) == nil && problem.Code == 5 && problem.Message == "Namespace not found" {
			return 0, true, true
		}
	}
	if result == nil {
		result = &struct{}{}
	}
	if resp.StatusCode/100 != 2 || json.Unmarshal(raw, result) != nil {
		return 0, false, false
	}
	header := resp.Header.Get("X-Pinecone-Request-LSN")
	if header == "" || !strings.HasPrefix(path, "/vectors/") {
		return 0, false, true
	}
	lsn, err := strconv.ParseInt(header, 10, 64)
	return lsn, err == nil, err == nil
}

// Probe outside the retried transaction. A concurrent registration always
// wins over this initial placement suggestion.
func (s Intents) probeOwner(ctx context.Context, c apix.Call) (bool, error) {
	cutoff := s.Index.NewOwnerCutoff
	if cutoff == "" {
		cutoff = "2026-12-17T00:00:00Z"
	}
	since, valid := ownerTime(cutoff)
	if !valid {
		return false, nil
	}
	uid := c.Tenant()
	user, err := docstore.Doc("users", uid)
	if err != nil {
		return false, err
	}
	eligible := false
	err = s.docs.FencedRead(ctx, c, uid, func(tx *docstore.Tx) error {
		eligible = false
		var profile map[string]any
		if found, e := tx.Get(user, &profile); e != nil || !found {
			return e
		}
		created, valid := ownerTime(profile["created_at"])
		eligible = valid && !created.Before(since)
		return nil
	})
	if err != nil || !eligible {
		return false, err
	}
	var stats struct{ Dimension int }
	if _, _, ok := s.Index.request(ctx, "/describe_index_stats", struct{}{}, &stats); !ok || stats.Dimension < 1 || stats.Dimension > 20000 {
		return false, nil
	}
	vector := make([]json.Number, stats.Dimension)
	for i := range vector {
		vector[i] = "0.0"
	}
	vector[0] = "1.0"
	query := map[string]any{"namespace": associationFamily, "vector": vector, "filter": map[string]any{"uid": map[string]string{"$eq": uid}}, "topK": 1, "includeValues": false, "includeMetadata": false}
	ctx, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	var result struct{ Matches []json.RawMessage }
	_, _, ok := s.Index.request(ctx, "/query", query, &result)
	return ok && result.Matches != nil && len(result.Matches) == 0, nil
}

func (a *AssociationIndex) probeEnabled() bool {
	enabled := false
	for part := range strings.SplitSeq(a.NewOwnerFamilies, ",") {
		switch strings.TrimSpace(part) {
		case "off", "none", "false", "0":
			return false
		case associationFamily:
			enabled = true
		}
	}
	return enabled
}

func ownerTime(value any) (time.Time, bool) {
	if stamp, ok := value.(time.Time); ok {
		return stamp, true
	}
	raw, ok := value.(string)
	if !ok {
		return time.Time{}, false
	}
	raw = strings.Replace(strings.TrimSpace(raw), " ", "T", 1)
	for _, layout := range []string{time.RFC3339Nano, "2006-01-02T15:04:05Z0700", "20060102T150405Z0700", "2006-01-02T15:04Z07:00", "2006-01-02T15:04Z0700"} {
		if stamp, err := time.Parse(layout, raw); err == nil {
			_, offset := stamp.Zone()
			return stamp, stamp.Year() > 0 && offset > -86400 && offset < 86400
		}
	}
	return time.Time{}, false
}
