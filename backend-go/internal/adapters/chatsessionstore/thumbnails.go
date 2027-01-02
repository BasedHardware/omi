package chatsessionstore

import (
	"context"
	"log/slog"
	"maps"
	"slices"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatsessions"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

// Python's chat file thumbnail policy (backend/utils/other/chat_file_thumbnails.py).
const (
	signedURLLifetime = 6 * 24 * time.Hour
	signedURLMinReuse = 2 * 24 * time.Hour
	signedURLPrefix   = "chat_files"
)

// SignedURLCache is Python's signed URL cache: redis_db's urls:{key} entries.
type SignedURLCache interface {
	// Get returns the cached URL and its remaining lifetime; "" when absent.
	Get(ctx context.Context, key string) (string, time.Duration, error)
	// Put stores url for lifetime, as cache_signed_url does.
	Put(ctx context.Context, key, url string, lifetime time.Duration) error
}

// Thumbnails signs owner-scoped chat file thumbnails at read time.
type Thumbnails struct {
	// Bucket is BUCKET_CHAT_FILES. Empty means unconfigured: any thumbnail refuses the page.
	Bucket string
	// Cache is Python's signed URL cache; nil reads as a miss and stores nothing.
	Cache SignedURLCache
	// Sign returns a V4 GET URL for bucket/path. Nil means this process cannot sign: a
	// thumbnail the cache cannot answer refuses the page rather than answer it differently.
	Sign func(ctx context.Context, bucket, path string) (string, error)
	// RefuseFailed refuses the page when Sign fails. Otherwise the thumbnail is blanked, as
	// Python does: a signer without its IAM grant would then blank every one unnoticed.
	RefuseFailed bool
	// Refused counts each refusal; nil counts nothing.
	Refused func()
}

func (t *Thumbnails) unsigned() error {
	if t.Refused != nil {
		t.Refused()
	}
	return &apix.Error{Status: 503, Reason: chatsessions.ThumbnailUnsigned, Detail: "Chat history unavailable"}
}

// RedisURLCache is redis_db's signed URL cache on the Redis Python's backend writes.
type RedisURLCache struct{ Redis *redisx.Client }

// Get is get_cached_signed_url, then get_cached_signed_url_ttl (0 unless the key expires).
func (c RedisURLCache) Get(ctx context.Context, key string) (string, time.Duration, error) {
	url, ok, err := c.Redis.Get(ctx, "urls:"+key)
	if err != nil || !ok || url == "" {
		return "", 0, err
	}
	ttl, exists, expires, err := c.Redis.TTL(ctx, "urls:"+key)
	if err != nil || !exists || !expires || ttl <= 0 {
		return url, 0, err
	}
	return url, ttl, nil
}

// Put is cache_signed_url: the entry expires a second before the signature.
func (c RedisURLCache) Put(ctx context.Context, key, url string, lifetime time.Duration) error {
	return c.Redis.SetEX(ctx, "urls:"+key, url, lifetime-time.Second)
}

// signMessage is sign_message_chat_thumbnails on one stored message, in place.
func (t *Thumbnails) signMessage(ctx context.Context, owner string, fields map[string]any) error {
	if files, ok := fields["files"].([]any); ok && len(files) > 0 {
		signed, err := t.signFiles(ctx, owner, files)
		if err != nil {
			return err
		}
		fields["files"] = signed
	}
	meta, ok := fields["metadata"].(string)
	if !ok || !strings.Contains(meta, "attachments") && !strings.Contains(meta, "resources") {
		return nil
	}
	signed, err := t.signMetadata(ctx, owner, meta)
	if err != nil {
		return err
	}
	fields["metadata"] = signed
	return nil
}

// signFiles signs each file's thumbnail into a copy; other items pass unchanged.
func (t *Thumbnails) signFiles(ctx context.Context, owner string, files []any) ([]any, error) {
	signed := slices.Clone(files)
	for i, item := range files {
		file, ok := item.(map[string]any)
		if !ok {
			continue
		}
		raw, ok := file["thumbnail"].(string)
		if !ok || raw == "" {
			continue
		}
		url, err := t.sign(ctx, owner, raw)
		if err != nil {
			return nil, err
		}
		if url != raw {
			copied := maps.Clone(file)
			copied["thumbnail"] = url
			signed[i] = copied
		}
	}
	return signed, nil
}

// signMetadata is sign_message_metadata_thumbnails: it re-encodes the JSON as Python's
// json.dumps does, and only when a thumbnail changed.
func (t *Thumbnails) signMetadata(ctx context.Context, owner, meta string) (string, error) {
	root, ok := parsePyJSON(meta)
	if !ok {
		return meta, nil
	}
	obj, ok := root.(*pyObject)
	if !ok {
		return meta, nil
	}
	changed := false
	for _, source := range []struct {
		field string
		keys  []string
	}{{"attachments", []string{"thumbnail"}}, {"resources", []string{"thumbnailURL", "thumbnailUrl"}}} {
		entries, listOK := obj.get(source.field).([]any)
		if !listOK {
			continue
		}
		for _, entry := range entries {
			record, recordOK := entry.(*pyObject)
			if !recordOK {
				continue
			}
			recordChanged, err := t.signRecord(ctx, owner, record, source.keys)
			if err != nil {
				return "", err
			}
			changed = changed || recordChanged
		}
	}
	if !changed {
		return meta, nil
	}
	return dumpPyJSON(root), nil
}

// signRecord signs one metadata entry's thumbnail keys in place: a URL replaces the value,
// an empty answer removes the key.
func (t *Thumbnails) signRecord(ctx context.Context, owner string, record *pyObject, keys []string) (bool, error) {
	changed := false
	for _, key := range keys {
		raw, ok := record.get(key).(string)
		if !ok || raw == "" {
			continue
		}
		url, err := t.sign(ctx, owner, raw)
		if err != nil {
			return false, err
		}
		if url == raw {
			continue
		}
		if url != "" {
			record.set(key, url)
		} else {
			record.remove(key)
		}
		changed = true
	}
	return changed, nil
}

// sign is sign_chat_file_thumbnail. Its only error is a refusal: apid cannot sign, or a
// signature failed under RefuseFailed.
func (t *Thumbnails) sign(ctx context.Context, owner, raw string) (string, error) {
	if strings.TrimSpace(t.Bucket) == "" {
		// Python's bucket is set in every deployment; apid without it cannot classify.
		return "", t.unsigned()
	}
	action, target := t.classify(owner, raw)
	switch action {
	case passthrough:
		return target, nil
	case strip:
		return "", nil
	case signPath:
	}
	bucket := strings.TrimSpace(t.Bucket)
	key := signedURLPrefix + "/" + bucket + "/" + target
	if t.Cache != nil {
		cached, remaining, err := t.Cache.Get(ctx, key)
		if err == nil && cached != "" && remaining >= signedURLMinReuse {
			return cached, nil
		}
	}
	if t.Sign == nil {
		return "", t.unsigned()
	}
	url, err := t.Sign(ctx, bucket, target)
	if err != nil || url == "" {
		if t.RefuseFailed {
			slog.WarnContext(ctx, "chat thumbnail signing failed", "error", err)
			return "", t.unsigned()
		}
		// Python degrades a failed signature to "" (record_fallback chat_files_signed_url).
		return "", nil
	}
	if t.Cache != nil {
		if err := t.Cache.Put(ctx, key, url, signedURLLifetime); err != nil {
			// cache_signed_url fails open (_cache_set_fail_open).
			slog.WarnContext(ctx, "chat thumbnail signed URL cache write failed", "error", err)
		}
	}
	return url, nil
}

type thumbnailAction int

const (
	strip thumbnailAction = iota
	passthrough
	signPath
)

// classify is _classify_chat_file_thumbnail.
func (t *Thumbnails) classify(owner, raw string) (thumbnailAction, string) {
	value := pyStrip(raw)
	if value == "" {
		return strip, ""
	}
	if !strings.Contains(value, "://") {
		if path, ok := ownedPath(owner, value); ok {
			return signPath, path
		}
		return strip, ""
	}
	parts, ok := urlSplit(value)
	if !ok {
		return strip, ""
	}
	if scheme := strings.ToLower(parts.scheme); scheme != "http" && scheme != "https" {
		return passthrough, value
	}
	bucket := strings.TrimSpace(t.Bucket)
	if bucket == "" {
		return passthrough, value
	}
	var raw2 string
	found := false
	switch host := strings.ToLower(parts.hostname); {
	case host == "storage.googleapis.com":
		if prefix := "/" + bucket + "/"; strings.HasPrefix(parts.path, prefix) {
			raw2, found = pyUnquote(parts.path[len(prefix):]), true
		}
	case host == strings.ToLower(bucket)+".storage.googleapis.com":
		raw2, found = pyUnquote(strings.TrimLeft(parts.path, "/")), true
	}
	if !found {
		return passthrough, value
	}
	if path, ok := ownedPath(owner, raw2); ok {
		return signPath, path
	}
	return strip, ""
}

// ownedPath is _validate_owned_chat_file_blob_path.
func ownedPath(owner, raw string) (string, bool) {
	if owner == "" || strings.ContainsAny(owner, "/\\\x00") || owner == "." || owner == ".." {
		return "", false
	}
	if raw == "" || strings.ContainsAny(raw, "\\\x00") || strings.HasPrefix(raw, "/") {
		return "", false
	}
	parts := strings.Split(raw, "/")
	if len(parts) < 2 || parts[0] != owner {
		return "", false
	}
	for _, part := range parts {
		if part == "" || part == "." || part == ".." {
			return "", false
		}
	}
	return raw, true
}

type splitURL struct{ scheme, hostname, path string }

// urlSplit is the part of urllib.parse.urlsplit classify reads: the scheme, the lowered host
// without credentials or port, and the raw path before any query or fragment.
func urlSplit(value string) (splitURL, bool) {
	var out splitURL
	colon := strings.IndexByte(value, ':')
	if colon > 0 && validScheme(value[:colon]) {
		out.scheme, value = strings.ToLower(value[:colon]), value[colon+1:]
	}
	if strings.HasPrefix(value, "//") {
		rest := value[2:]
		end := strings.IndexAny(rest, "/?#")
		if end < 0 {
			end = len(rest)
		}
		netloc := rest[:end]
		value = rest[end:]
		if (strings.Contains(netloc, "[") && !strings.Contains(netloc, "]")) ||
			(strings.Contains(netloc, "]") && !strings.Contains(netloc, "[")) {
			return out, false
		}
		host := netloc[strings.LastIndexByte(netloc, '@')+1:]
		if strings.HasPrefix(host, "[") {
			host = host[1:strings.IndexByte(host, ']')]
		} else if i := strings.IndexByte(host, ':'); i >= 0 {
			host = host[:i]
		}
		out.hostname = strings.ToLower(host)
	}
	if end := strings.IndexAny(value, "?#"); end >= 0 {
		value = value[:end]
	}
	out.path = value
	return out, true
}

func validScheme(s string) bool {
	for i, r := range s {
		alpha := r >= 'a' && r <= 'z' || r >= 'A' && r <= 'Z'
		other := r >= '0' && r <= '9' || r == '+' || r == '-' || r == '.'
		if !alpha && (i == 0 || !other) {
			return false
		}
	}
	return true
}

// pyUnquote is urllib.parse.unquote: valid %XX escapes become bytes, decoded as UTF-8 with
// replacement; anything else stays as written.
func pyUnquote(s string) string {
	if !strings.Contains(s, "%") {
		return s
	}
	var b []byte
	for i := 0; i < len(s); i++ {
		if s[i] == '%' && i+2 < len(s) && isHex(s[i+1]) && isHex(s[i+2]) {
			b = append(b, unhex(s[i+1])<<4|unhex(s[i+2]))
			i += 2
			continue
		}
		b = append(b, s[i])
	}
	return strings.ToValidUTF8(string(b), string(utf8.RuneError))
}

func isHex(c byte) bool { return c >= '0' && c <= '9' || c >= 'a' && c <= 'f' || c >= 'A' && c <= 'F' }

func unhex(c byte) byte {
	switch {
	case c >= 'a':
		return c - 'a' + 10
	case c >= 'A':
		return c - 'A' + 10
	default:
		return c - '0'
	}
}

// pyStrip is str.strip(): Unicode whitespace, as Python defines it.
func pyStrip(s string) string {
	return strings.TrimFunc(s, func(r rune) bool {
		switch r {
		case ' ', '\t', '\n', '\v', '\f', '\r', 0x1c, 0x1d, 0x1e, 0x1f, 0x85, 0xa0, 0x1680, 0x2028, 0x2029, 0x202f, 0x205f, 0x3000:
			return true
		}
		return r >= 0x2000 && r <= 0x200a
	})
}
