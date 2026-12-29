package chatread

import (
	"context"
	"encoding/json"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func (p Ports) thumbnails(ctx context.Context, c apix.Call, msg row) {
	files := optional[[]row](msg["files"])
	for _, file := range files {
		if raw, ok := file["thumbnail"].(string); ok && raw != "" {
			file["thumbnail"] = p.sign(ctx, c, raw)
		}
	}
	s := optional[string](msg["metadata"])
	var meta row
	if s == "" || json.Unmarshal([]byte(s), &meta) != nil {
		return
	}
	changed := false
	for k, keys := range map[string][]string{"resources": {"thumbnailURL", "thumbnailUrl"}, "attachments": {"thumbnail"}} {
		entries := optional[[]any](meta[k])
		for _, item := range entries {
			entry := optional[row](item)
			for _, key := range keys {
				changed = p.update(ctx, c, entry, key) || changed
			}
		}
	}
	if changed {
		if b, err := json.Marshal(meta); err == nil {
			msg["metadata"] = string(b)
		}
	}
}

func (p Ports) update(ctx context.Context, c apix.Call, entry row, key string) bool {
	raw := optional[string](entry[key])
	if raw == "" {
		return false
	}
	signed := p.sign(ctx, c, raw)
	if signed == raw {
		return false
	}
	if signed == "" {
		delete(entry, key)
	} else {
		entry[key] = signed
	}
	return true
}

func (p Ports) sign(ctx context.Context, c apix.Call, raw string) string {
	value := strings.TrimSpace(raw)
	path, owned := storagePath(p.Bucket, value)
	if !owned {
		return value
	}
	parts := strings.Split(path, "/")
	if len(parts) < 2 || parts[0] != c.Tenant() || strings.ContainsAny(path, "\\\x00") || p.Bucket == "" {
		return ""
	}
	for _, part := range parts {
		if part == "" || part == "." || part == ".." {
			return ""
		}
	}
	const minimumTTL = 2 * 24 * 60 * 60
	const signedTTL = 6 * 24 * 60 * 60
	key := "urls:chat_files/" + p.Bucket + "/" + path
	if p.Cache != nil {
		if cached, ttl, err := p.Cache.Lookup(ctx, c, key); err == nil && cached != "" && ttl >= minimumTTL {
			return cached
		}
	}
	url, err := p.Sign(ctx, c, path)
	if err != nil {
		return ""
	}
	if p.Cache != nil && url != "" {
		if err := p.Cache.Save(ctx, c, key, url, signedTTL-1); err != nil {
			return url
		}
	}
	return url
}

// storagePath recognizes canonical paths and both GCS URL forms. Other
// hosts are never sent to the signer. Decode only URL paths, exactly once.
func storagePath(bucket, value string) (string, bool) {
	scheme, rest, url := strings.Cut(value, "://")
	if !url {
		return value, true
	}
	if bucket == "" || (!strings.EqualFold(scheme, "http") && !strings.EqualFold(scheme, "https")) {
		return value, false
	}
	authority, path, _ := strings.Cut(rest, "/")
	if i := strings.LastIndexByte(authority, '@'); i >= 0 {
		authority = authority[i+1:]
	}
	host, _, _ := strings.Cut(authority, ":")
	switch strings.ToLower(host) {
	case "storage.googleapis.com":
		var ok bool
		path, ok = strings.CutPrefix(path, bucket+"/")
		if !ok {
			return value, false
		}
	case strings.ToLower(bucket) + ".storage.googleapis.com":
		path = strings.TrimLeft(path, "/")
	default:
		return value, false
	}
	if i := strings.IndexAny(path, "?#"); i >= 0 {
		path = path[:i]
	}
	var b strings.Builder
	for len(path) > 0 {
		if path[0] != '%' {
			b.WriteByte(path[0])
			path = path[1:]
			continue
		}
		if len(path) < 3 {
			return "", true
		}
		n, err := strconv.ParseUint(path[1:3], 16, 8)
		if err != nil {
			return "", true
		}
		b.WriteByte(byte(n))
		path = path[3:]
	}
	if !utf8.ValidString(b.String()) {
		return "", true
	}
	return b.String(), true
}
