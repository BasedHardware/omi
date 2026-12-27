package objectlake

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strings"

	"google.golang.org/api/cloudkms/v1"
	"google.golang.org/api/googleapi"
)

func (r Reader) spaceKey(ctx context.Context, wrapped string) ([]byte, error) {
	response, err := r.KMS.Projects.Locations.KeyRings.CryptoKeys.Decrypt(r.KMSKey, &cloudkms.DecryptRequest{Ciphertext: wrapped}).Context(ctx).Do()
	if err != nil {
		if ctx.Err() != nil {
			return nil, ctx.Err()
		}
		if api, ok := errors.AsType[*googleapi.Error](err); ok && api.Code == http.StatusBadRequest {
			message := strings.ToLower(api.Message)
			var body struct {
				Error struct {
					Status string `json:"status"`
				} `json:"error"`
			}
			if json.Unmarshal([]byte(api.Body), &body) == nil && body.Error.Status == "FAILED_PRECONDITION" && (strings.Contains(message, "destroyed") || strings.Contains(message, "disabled")) {
				return nil, ErrShredded
			}
		}
		return nil, unavailable(err)
	}
	key, err := base64.StdEncoding.Strict().DecodeString(response.Plaintext)
	if err != nil || len(key) != 32 {
		clear(key)
		return nil, ErrUnavailable
	}
	return key, nil
}

func (r Reader) download(ctx context.Context, ref objectRef) (payload []byte, err error) {
	resp, err := r.Storage.Objects.Get(ref.bucket, ref.key).Context(ctx).Download()
	if err != nil {
		if ctx.Err() != nil {
			return nil, ctx.Err()
		}
		if api, ok := errors.AsType[*googleapi.Error](err); ok && api.Code == http.StatusNotFound {
			return nil, ErrAbsent
		}
		return nil, unavailable(err)
	}
	defer func() {
		if closeErr := resp.Body.Close(); closeErr != nil && err == nil {
			payload = nil
			err = unavailable(closeErr)
		}
	}()
	data, err := io.ReadAll(io.LimitReader(resp.Body, ref.size+1))
	if err != nil {
		if ctx.Err() != nil {
			return nil, ctx.Err()
		}
		return nil, unavailable(err)
	}
	if int64(len(data)) != ref.size {
		return nil, ErrCorrupt
	}
	return data, nil
}

// statusError is a provider failure that retries as ErrUnavailable. It carries
// the HTTP status only. Message and body can echo object names.
type statusError struct{ status int }

func (e *statusError) Error() string {
	return fmt.Sprintf("objectlake: unavailable (status %d)", e.status)
}

func (e *statusError) Unwrap() error { return ErrUnavailable }

func (e *statusError) Status() int { return e.status }

func unavailable(err error) error {
	// A shorter provider timeout can expire while the caller is still live.
	// Keep the sentinel without exposing provider details.
	for _, cause := range []error{context.Canceled, context.DeadlineExceeded} {
		if errors.Is(err, cause) {
			return errors.Join(ErrUnavailable, cause)
		}
	}
	if api, ok := errors.AsType[*googleapi.Error](err); ok {
		return &statusError{status: api.Code}
	}
	return ErrUnavailable
}
