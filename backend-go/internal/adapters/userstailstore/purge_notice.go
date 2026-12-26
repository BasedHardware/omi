package userstailstore

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/url"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/cloudhttp"
)

// ConversationNotice sends an in-scope workerd notice with an audience-bound ID token.
func ConversationNotice(origin string, token cloudhttp.Token) func(context.Context, string, string) error {
	u, err := url.Parse(origin)
	valid := err == nil && u.Hostname() != "" && u.User == nil && u.Path == "" && u.RawQuery == "" && u.Fragment == "" && !u.ForceQuery && (u.Scheme == "https" || u.Scheme == "http" && u.Hostname() == "127.0.0.1")
	client := http.Client{CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	return func(ctx context.Context, uid, cid string) error {
		if !valid || token == nil {
			return errUnsupported
		}
		data, e := json.Marshal(doc{"version": 1, "uid": uid, "conversation_id": cid})
		if e != nil {
			return e
		}
		ctx, cancel := context.WithTimeout(ctx, 5*time.Second)
		defer cancel()
		identity, e := token(ctx)
		if e != nil || identity == "" {
			return errors.New("workerd identity unavailable")
		}
		req, e := http.NewRequestWithContext(ctx, http.MethodPost, origin+"/internal/batch/privacy/conversation-delete", bytes.NewReader(data))
		if e != nil {
			return e
		}
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Authorization", "Bearer "+identity)
		res, e := client.Do(req)
		if e != nil {
			return e
		}
		if res.Body.Close() != nil || res.StatusCode != http.StatusNoContent {
			return errors.New("workerd notice rejected")
		}
		return nil
	}
}
