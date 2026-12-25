package gcsstore

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"net/url"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/screenframes"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// SignGET signs a host-only GET with an unsigned payload.
func (s *Store) SignGET(ctx context.Context, key string, ttl time.Duration) (string, error) {
	return s.sign(ctx, key, ttl, s.cfg.Clock.Now().UTC())
}

func (s *Store) sign(ctx context.Context, key string, ttl time.Duration, now time.Time) (string, error) {
	if err := ctx.Err(); err != nil {
		return "", err
	}
	if ttl < time.Second || ttl > 7*24*time.Hour || key == "" {
		return "", errors.New("gcs: invalid signing input")
	}
	const algorithm = "GOOG4-RSA-SHA256"
	scope := now.Format("20060102") + "/auto/storage/goog4_request"
	stamp := now.Format("20060102T150405Z")
	query := url.Values{
		"X-Goog-Algorithm":     {algorithm},
		"X-Goog-Credential":    {s.cfg.Email + "/" + scope},
		"X-Goog-Date":          {stamp},
		"X-Goog-Expires":       {strconv.FormatInt(int64(ttl/time.Second), 10)},
		"X-Goog-SignedHeaders": {"host"},
	}.Encode()
	parts := strings.Split(s.cfg.Bucket+"/"+key, "/")
	for i, p := range parts {
		parts[i] = strings.ReplaceAll(url.QueryEscape(p), "+", "%20")
	}
	uri := "/" + strings.Join(parts, "/")
	canonical := "GET\n" + uri + "\n" + query + "\nhost:storage.googleapis.com\n\nhost\nUNSIGNED-PAYLOAD"
	digest := sha256.Sum256([]byte(canonical))
	payload := algorithm + "\n" + stamp + "\n" + scope + "\n" + hex.EncodeToString(digest[:])
	ctx, cancel := context.WithTimeout(ctx, s.cfg.Endpoint.Timeout)
	defer cancel()
	sig, err := s.cfg.SignBlob(ctx, []byte(payload))
	if err != nil {
		return "", err
	}
	if len(sig) == 0 {
		return "", errors.New("gcs: missing signature")
	}
	return "https://storage.googleapis.com" + uri + "?" + query + "&X-Goog-Signature=" + hex.EncodeToString(sig), nil
}

// Sign issues both authorized screenshot URLs at the same instant.
func (s *Store) Sign(ctx context.Context, call apix.Call, o screenframes.Object) (screenframes.SignedPair, error) {
	var pair screenframes.SignedPair
	key, err := objectKey(call, o)
	if err != nil {
		return pair, err
	}
	if o.Conversation == "" {
		return pair, errors.New("gcs: missing conversation")
	}
	now := s.cfg.Clock.Now().UTC().Truncate(time.Second)
	pair.Content, err = s.sign(ctx, key, time.Hour, now)
	if err != nil {
		return pair, err
	}
	pair.Thumbnail, err = s.sign(ctx, thumb(key), time.Hour, now)
	pair.ContentExpires = now.Add(time.Hour)
	pair.ThumbnailExpires = pair.ContentExpires
	return pair, err
}
