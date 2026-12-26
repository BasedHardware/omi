package convwritestore

import (
	"context"
	"net/url"
	"strings"
	"time"

	"google.golang.org/api/idtoken"

	"github.com/BasedHardware/omi/backend-go/internal/platform/httpx"
)

type projection struct {
	Status   string `json:"status"`
	Attempts int64  `json:"attempt_count"`
	Outcome  string `json:"terminal_outcome"`
}

// WithWorker configures the existing workerd status endpoint. An absent endpoint,
// timeout or rejected projection leaves the Firestore status retryable.
func (s *Store) WithWorker(origin, audience string) {
	origin = strings.TrimRight(origin, "/")
	u, err := url.Parse(origin)
	if err != nil || u.Scheme != "https" || u.Hostname() == "" || u.User != nil || u.Path != "" || u.RawQuery != "" || u.Fragment != "" || audience == "" {
		return
	}
	const deadline = 1500 * time.Millisecond
	slots := make(chan struct{}, 4)
	s.worker = func(ctx context.Context, uid, id, job string, revision int64) *projection {
		select {
		case slots <- struct{}{}:
			defer func() { <-slots }()
		default:
			return nil
		}
		ctx, cancel := context.WithTimeout(ctx, deadline)
		defer cancel()
		tokens, err := idtoken.NewTokenSource(ctx, audience)
		if err != nil {
			return nil
		}
		token, err := tokens.Token()
		if err != nil {
			return nil
		}
		client, err := httpx.New(origin, 1, deadline, s.Clock)
		if err != nil {
			return nil
		}
		defer client.Close()
		return fetchStatus(ctx, client, token.AccessToken, uid, id, job, revision)
	}
}

func fetchStatus(ctx context.Context, client *httpx.Client, token, uid, id, job string, revision int64) *projection {
	result := projection{Attempts: -1}
	fault := client.Do(ctx, httpx.Request{Method: "POST", Path: "/internal/finalization/status", Body: map[string]any{"owner": uid, "conversation": id, "job": job, "revision": revision}, Header: map[string]string{"Authorization": "Bearer " + token}, Out: &result})
	if fault != nil || result.Attempts < 0 {
		return nil
	}
	switch result.Status {
	case "queued", "leased", "blocked_byok", "dead_letter", "completed":
	default:
		return nil
	}
	switch result.Outcome {
	case "unknown", "failure", "success", "stale":
		return &result
	}
	return nil
}
