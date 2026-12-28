package convwritestore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"maps"
	"net/url"
	"strconv"
	"strings"
	"time"

	"github.com/google/uuid"
	"google.golang.org/genproto/googleapis/type/latlng"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
)

type indexClient struct {
	origin, key string
	timeout     time.Duration
	disabled    bool
}

// WithIndex uses the keyword projection settings already consumed by Python.
func (s *Polls) WithIndex(origin, key, writes, seconds string) {
	if key == "" || origin == "" {
		return
	}
	timeout, err := strconv.Atoi(strings.TrimSpace(seconds))
	if err != nil || timeout < 1 || timeout > 30 {
		timeout = 5
	}
	cfg := &indexClient{origin: origin, key: key, timeout: time.Duration(timeout) * time.Second}
	switch strings.ToLower(strings.TrimSpace(writes)) {
	case "false", "0", "off", "no":
		cfg.disabled = true
	}
	s.index = cfg
}

// Indexing is best effort. Only the retry job survives a failed projection.
func (s *Polls) syncIndex(ctx context.Context, c apix.Call, id string) {
	if s.index == nil || c.Err() != nil {
		return
	}
	uid := c.Tenant()
	var skip bool
	var fields map[string]any
	err := s.Docs.ReadTenant(ctx, c, func(tx docstore.TenantReadTx) error {
		var user map[string]any
		if _, e := tx.Get(nil, &user); e != nil {
			return e
		}
		if user["data_protection_level"] == "e2ee" {
			return nil
		}
		if s.index.disabled {
			skip = true
			return nil
		}
		var projectionFields = []string{"id", "structured", "created_at", "discarded", "deleted", "recording", "home_hidden_reason", "pre_pairing_quarantined", "dream_duplicate_of", "started_at", "finished_at", "geolocation"}
		docs, e := tx.GetMasked("conversations", []string{id}, projectionFields)
		if e != nil {
			return e
		}
		if len(docs) > 0 && docs[0].Exists {
			fields = docs[0].Fields
		}
		return nil
	})
	if skip || c.Err() != nil {
		return
	}
	if err == nil && s.sendIndex(ctx, uid, id, fields) {
		return
	}
	sum := sha256.Sum256([]byte("search-index\x00" + uid + "\x00" + id))
	ref, e := docstore.Doc("conversation_search_index_jobs", hex.EncodeToString(sum[:20]))
	if e != nil {
		return
	}
	retry := map[string]any{"uid": uid, "conversation_id": id, "requested_revision": strings.ReplaceAll(uuid.NewString(), "-", ""), "requested_at": docstore.ServerTimestamp, "due_at": s.Clock.Now().Add(time.Minute)}
	if e = s.Docs.Fenced(ctx, c, uid, func(tx *docstore.Tx) error { return tx.Merge(ref, retry) }); e != nil {
		return
	}
}

func (s *Polls) sendIndex(ctx context.Context, uid, id string, card map[string]any) bool {
	const path = "/collections/conversations/documents/"
	req := httpx.Request{Header: map[string]string{"X-TYPESENSE-API-KEY": s.index.key}}
	deleting := card == nil || truthy(card["recording"]) || truthy(card["deleted"]) || truthy(card["dream_duplicate_of"]) || card["pre_pairing_quarantined"] == true || card["home_hidden_reason"] == "pre_account_untrusted_capture"
	if deleting {
		if strings.Contains(id, "`") {
			return true
		}
		req.Method = "DELETE"
		req.Path = path + "?filter_by=" + url.QueryEscape("id:=`"+id+"` && userId:=`"+uid+"`")
	} else {
		body := indexDocument(uid, id, card)
		if body == nil {
			return true
		}
		req.Method = "POST"
		req.Path = path + "?action=upsert"
		req.Body = body
	}
	client, err := httpx.New(s.index.origin, 1, s.index.timeout, s.Clock)
	if err != nil {
		return false
	}
	defer client.Close()
	fault := client.Do(ctx, req)
	return fault == nil || fault.Status >= 200 && fault.Status < 300 || deleting && fault.Status == 404
}

func indexDocument(uid, id string, card map[string]any) map[string]any {
	out := map[string]any{"id": strings.TrimSpace(id), "userId": uid, "discarded": truthy(card["discarded"])}
	for _, key := range []string{"created_at", "started_at", "finished_at"} {
		switch v := card[key].(type) {
		case time.Time:
			out[key] = v.Unix()
		case int64:
			out[key] = v
		case float64:
			out[key] = int64(v)
		}
	}
	if out["created_at"] == nil || out["id"] == "" {
		return nil
	}
	structured, ok := card["structured"].(map[string]any)
	if !ok {
		structured = map[string]any{}
	} else {
		structured = maps.Clone(structured)
	}
	if category, valid := structured["category"].(string); !valid || strings.TrimSpace(category) == "" {
		structured["category"] = "other"
	}
	out["structured"] = indexValue(structured)
	switch point := card["geolocation"].(type) {
	case *latlng.LatLng:
		out["geolocation"] = []float64{point.Latitude, point.Longitude}
	case map[string]any:
		lat, latOK := coordinate(point["latitude"])
		lng, lngOK := coordinate(point["longitude"])
		if latOK && lngOK {
			out["geolocation"] = []float64{lat, lng}
		}
	}
	return out
}

func coordinate(v any) (float64, bool) {
	switch n := v.(type) {
	case int64:
		return float64(n), true
	case float64:
		return n, true
	}
	return 0, false
}

func indexValue(value any) any {
	switch v := value.(type) {
	case time.Time:
		return v.Unix()
	case map[string]any:
		for key, x := range v {
			v[key] = indexValue(x)
		}
	case []any:
		for i, x := range v {
			v[i] = indexValue(x)
		}
	case *latlng.LatLng:
		return []float64{v.Latitude, v.Longitude}
	case bool, float64, int64, string, nil:
	default:
		return nil
	}
	return value
}
