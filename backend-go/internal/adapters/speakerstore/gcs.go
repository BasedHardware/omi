package speakerstore

import (
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"net"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"time"

	"google.golang.org/api/googleapi"
	"google.golang.org/api/iamcredentials/v1"
	"google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// GCSObjects binds a configured speech-profiles bucket and IAM signing principal.
type GCSObjects struct {
	Storage     *storage.Service
	IAM         *iamcredentials.Service
	Bucket      string
	SignerEmail string
	Clock       clock.Clock
}

// Exists checks metadata without downloading the object.
func (g GCSObjects) Exists(ctx context.Context, path string) (bool, error) {
	_, err := g.Storage.Objects.Get(g.Bucket, path).Fields("name").Context(ctx).Do()
	if response, ok := errors.AsType[*googleapi.Error](err); ok && response.Code == http.StatusNotFound {
		return false, nil
	}
	return err == nil, err
}

// List enumerates object names under a tenant's prefix.
func (g GCSObjects) List(ctx context.Context, prefix string) ([]string, error) {
	var paths []string
	err := g.Storage.Objects.List(g.Bucket).Prefix(prefix).Fields("nextPageToken,items(name)").Pages(ctx, func(page *storage.Objects) error {
		for _, item := range page.Items {
			paths = append(paths, item.Name)
		}
		return nil
	})
	return paths, err
}

// SignGET builds a V4 signed GET URL with IAM signBlob and no local private key.
func (g GCSObjects) SignGET(ctx context.Context, path string, ttl time.Duration) (string, error) {
	const host = "storage.googleapis.com"
	const algorithm = "GOOG4-RSA-SHA256"
	now := g.Clock.Now().UTC()
	scope := now.Format("20060102") + "/auto/storage/goog4_request"
	stamp := now.Format("20060102T150405Z")
	query := url.Values{
		"X-Goog-Algorithm":     {algorithm},
		"X-Goog-Credential":    {g.SignerEmail + "/" + scope},
		"X-Goog-Date":          {stamp},
		"X-Goog-Expires":       {strconv.FormatInt(int64(ttl/time.Second), 10)},
		"X-Goog-SignedHeaders": {"host"},
	}
	uri := "/" + escapeSegments(g.Bucket+"/"+path)
	canonicalQuery := query.Encode()
	req := strings.Join([]string{"GET", uri, canonicalQuery, "host:" + host + "\n", "host", "UNSIGNED-PAYLOAD"}, "\n")
	hash := sha256.Sum256([]byte(req))
	payload := strings.Join([]string{algorithm, stamp, scope, hex.EncodeToString(hash[:])}, "\n")
	signed, err := g.IAM.Projects.ServiceAccounts.SignBlob("projects/-/serviceAccounts/"+g.SignerEmail,
		&iamcredentials.SignBlobRequest{Payload: base64.StdEncoding.EncodeToString([]byte(payload))}).Context(ctx).Do()
	if err != nil {
		return "", err
	}
	sig, err := base64.StdEncoding.DecodeString(signed.SignedBlob)
	if err != nil || len(sig) == 0 {
		return "", errors.New("speakerstore: invalid IAM signature")
	}
	return "https://" + host + uri + "?" + canonicalQuery + "&X-Goog-Signature=" + hex.EncodeToString(sig), nil
}

func escapeSegments(path string) string {
	parts := strings.Split(path, "/")
	for i, part := range parts {
		parts[i] = strings.ReplaceAll(url.QueryEscape(part), "+", "%20")
	}
	return strings.Join(parts, "/")
}

// Delete treats an already removed object as a successful retry.
func (g GCSObjects) Delete(ctx context.Context, path string) error {
	ctx, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	for delay := time.Second; ; delay *= 2 {
		attempt, stop := context.WithTimeout(ctx, 10*time.Second)
		err := g.Storage.Objects.Delete(g.Bucket, path).Context(attempt).Do()
		stop()
		if err == nil {
			return nil
		}
		if response, ok := errors.AsType[*googleapi.Error](err); ok {
			switch response.Code {
			case http.StatusNotFound:
				return nil
			case http.StatusRequestTimeout, http.StatusTooManyRequests, http.StatusInternalServerError, http.StatusBadGateway, http.StatusServiceUnavailable, http.StatusGatewayTimeout:
			default:
				return err
			}
		} else if _, ok := errors.AsType[net.Error](err); !ok {
			return err
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-g.Clock.After(delay):
		}
	}
}
