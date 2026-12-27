// Package oauth handles provider requests and refresh results.
package oauth

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"math"
	"net/http"
	"net/url"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/taskintegrations"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pyvalue"
)

// Do sends a request to a fixed provider origin.
func Do(ctx context.Context, c apix.Call, client *http.Client, method, target, authorization, content string, reader io.Reader) (int, taskintegrations.Document, error) {
	endpoint, e := url.Parse(target)
	if e != nil {
		return 0, nil, e
	}
	var origin string
	switch endpoint.Host {
	case "todoist.com":
		origin = "https://todoist.com"
	case "oauth2.googleapis.com":
		origin = "https://oauth2.googleapis.com"
	case "api.todoist.com":
		origin = "https://api.todoist.com"
	case "api.clickup.com":
		origin = "https://api.clickup.com"
	case "app.asana.com":
		origin = "https://app.asana.com"
	case "tasks.googleapis.com":
		origin = "https://tasks.googleapis.com"
	default:
		return 0, nil, errors.New("unknown task provider")
	}
	req, err := http.NewRequestWithContext(ctx, method, origin, reader)
	if err != nil {
		return 0, nil, err
	}
	req.URL.Path, req.URL.RawPath, req.URL.RawQuery = endpoint.Path, endpoint.RawPath, endpoint.RawQuery
	if authorization != "" {
		req.Header.Set("Authorization", authorization)
	}
	if content != "" {
		req.Header.Set("Content-Type", content)
	}
	if err = c.Err(); err != nil {
		return 0, nil, err
	}
	resp, err := client.Do(req)
	if err != nil {
		return 0, nil, err
	}

	raw, err := io.ReadAll(io.LimitReader(resp.Body, 64<<20))
	closeErr := resp.Body.Close()
	if err != nil {
		return 0, nil, errors.Join(err, closeErr)
	}
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	var body taskintegrations.Document
	if err = decoder.Decode(&body); err != nil && resp.StatusCode == http.StatusBadRequest {
		body = taskintegrations.Document{"error_description": string(raw)}
	}
	return resp.StatusCode, body, err
}

// Rotation returns nil for a lifetime that timedelta would reject.
func Rotation(clk clock.Clock, result taskintegrations.Document) taskintegrations.Document {
	patch := taskintegrations.Document{"connected": true, "access_token": result["access_token"]}
	if taskintegrations.String(result, "refresh_token") != "" {
		patch["refresh_token"] = result["refresh_token"]
	}
	if pyvalue.WithNumber(result["expires_in"]) {
		var seconds float64
		switch ttl := result["expires_in"].(type) {
		case json.Number:
			var err error
			seconds, err = ttl.Float64()
			if err != nil || math.Abs(seconds) > math.MaxInt64/float64(time.Second) {
				return nil
			}
		case bool:
			seconds = 1
		default:
			return nil
		}
		if seconds != 0 {
			at := clk.Now().UTC().Add(time.Duration(math.RoundToEven(seconds*1e6)) * time.Microsecond)
			format := "2006-01-02T15:04:05-07:00"
			if at.Nanosecond()/1000 != 0 {
				format = "2006-01-02T15:04:05.000000-07:00"
			}
			patch["expires_at"] = at.Format(format)
		}
	}
	return patch
}
