package insightstore

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json"
	"strings"
	"time"
)

const (
	graphCursorSource = "canonical_memory_graph"
	graphCursorMode   = "canonical_graph"
	graphCursorFilter = "canonical_graph_v2:updated_at_desc:memory_id_desc:"
)

type revision struct {
	generation int64
	sequence   int64
	commit     string
}

type cursorCodec struct {
	key []byte
	ttl time.Duration
}

type cursorPosition struct {
	Micros *int64 `json:"created_at_ms"`
	ID     string `json:"memory_id"`
}

type cursorClaims struct {
	Generation *int64         `json:"account_generation"`
	Expires    int64          `json:"expires_at_epoch_seconds"`
	Filter     string         `json:"filter_hash"`
	Position   cursorPosition `json:"keyset"`
	Order      []string       `json:"keyset_order"`
	Sequence   *int64         `json:"projection_generation"`
	Mode       string         `json:"read_mode"`
	Schema     int            `json:"schema_version"`
	Source     string         `json:"source"`
	UID        string         `json:"uid"`
}

func (c cursorCodec) sign(payload string) string {
	mac := hmac.New(sha256.New, c.key)
	mac.Write([]byte(payload))
	return base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
}

func (c cursorCodec) encode(uid string, rev revision, now, updated time.Time, id string) (string, error) {
	micros := updated.UnixMicro()
	data, err := canonicalJSON(map[string]any{
		"account_generation": rev.generation, "expires_at_epoch_seconds": now.Unix() + max(1, int64(c.ttl/time.Second)),
		"filter_hash":  graphCursorFilter + rev.commit,
		"keyset":       map[string]any{"created_at_ms": micros, "memory_id": id},
		"keyset_order": []any{"created_at_desc", "memory_id_desc"}, "projection_generation": rev.sequence,
		"read_mode": graphCursorMode, "schema_version": int64(1), "source": graphCursorSource, "uid": uid,
	})
	if err != nil {
		return "", err
	}
	segment := base64.RawURLEncoding.EncodeToString(data)
	return "v3." + segment + "." + c.sign(segment), nil
}

func (c cursorCodec) decode(token, uid string, rev revision, now time.Time) (time.Time, string, bool) {
	version, rest, _ := strings.Cut(token, ".")
	payload, signature, _ := strings.Cut(rest, ".")
	if version != "v3" || !hmac.Equal([]byte(c.sign(payload)), []byte(signature)) {
		return time.Time{}, "", false
	}
	raw, err := base64.RawURLEncoding.DecodeString(payload)
	if err != nil {
		return time.Time{}, "", false
	}
	var claims cursorClaims
	if err := json.Unmarshal(raw, &claims); err != nil || !claims.valid(uid, rev, now) {
		return time.Time{}, "", false
	}
	return time.UnixMicro(*claims.Position.Micros).UTC(), claims.Position.ID, true
}

func (c cursorClaims) valid(uid string, rev revision, now time.Time) bool {
	return c.Schema == 1 && c.UID == uid && c.Source == graphCursorSource && c.Mode == graphCursorMode &&
		c.Filter == graphCursorFilter+rev.commit && c.Expires >= now.Unix() &&
		c.Generation != nil && *c.Generation == rev.generation && c.Sequence != nil && *c.Sequence == rev.sequence &&
		len(c.Order) == 2 && c.Order[0] == "created_at_desc" && c.Order[1] == "memory_id_desc" &&
		c.Position.Micros != nil && *c.Position.Micros >= 0 && *c.Position.Micros < 253402300800000000 &&
		strings.TrimSpace(c.Position.ID) != "" && !strings.Contains(c.Position.ID, "/")
}
