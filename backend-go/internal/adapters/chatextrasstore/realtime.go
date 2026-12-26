package chatextrasstore

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/api/userstail"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// DesktopQuota reads the same plan and monthly counters as the usage-quota endpoint.
type DesktopQuota struct{ Reader userstail.QuotaReader }

// Snapshot has no BYOK exemption for a managed realtime token.
func (q DesktopQuota) Snapshot(ctx context.Context, call apix.Call, _, platform string) (chatextras.Budget, error) {
	if call.Tenant() == "omi-release-probe" {
		return chatextras.Budget{}, nil
	}
	row, err := q.Reader.Quota(ctx, call, platform)
	if err != nil {
		return chatextras.Budget{}, err
	}
	b := chatextras.Budget{Plan: row.Type, Name: row.Plan, Unit: row.Unit, Used: row.Used, Limit: row.Limit, Overage: row.Overage}
	if row.Reset != nil {
		b.ResetAt = *row.Reset
	}
	return b, nil
}

// Mint sends a single provider-specific request without retries.
type Mint struct {
	OpenAI, Gemini string
	Transport      http.RoundTripper
}

func (m Mint) request(ctx context.Context, r chatextras.MintRequest) (*http.Request, error) {
	var url, header, key string
	var payload row
	switch r.Provider {
	case "openai":
		url = "https://api.openai.com/v1/realtime/client_secrets"
		header, key = "Authorization", "Bearer "+m.OpenAI
		payload = row{"session": row{"type": "realtime", "model": r.Model}}
	case "gemini":
		url = "https://generativelanguage.googleapis.com/v1alpha/auth_tokens"
		header, key = "x-goog-api-key", m.Gemini
		payload = row{"uses": r.Uses, "expireTime": r.Expires, "newSessionExpireTime": r.StartBy}
	default:
		return nil, errors.New("unknown realtime provider")
	}
	body, err := json.Marshal(payload)
	if err != nil {
		return nil, err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, url, bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	req.Header.Set(header, key)
	req.Header.Set("Content-Type", "application/json")
	return req, nil
}

// Create returns the ephemeral token or only the error facts needed by the handler.
func (m Mint) Create(ctx context.Context, call apix.Call, r chatextras.MintRequest) (chatextras.Secret, error) {
	var s chatextras.Secret
	req, err := m.request(ctx, r)
	if err != nil {
		return s, err
	}
	client := http.Client{Timeout: 15 * time.Second, Transport: m.Transport, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	if err = call.Err(); err != nil {
		return s, err
	}
	res, err := client.Do(req)
	if err != nil {
		return s, err
	}
	const limit = 1 << 20
	raw, err := io.ReadAll(io.LimitReader(res.Body, limit+1))
	if closeErr := res.Body.Close(); err != nil || closeErr != nil || len(raw) > limit {
		return s, errors.New("realtime response unavailable")
	}
	s.Status = res.StatusCode
	if s.Status < 200 || s.Status >= 300 {
		s.Code, s.Message = providerError(raw)
		return s, nil
	}
	if !json.Valid(raw) {
		return s, errors.New("invalid realtime response")
	}
	var fields map[string]json.RawMessage
	if valid := json.Unmarshal(raw, &fields) == nil; !valid || fields == nil {
		s.Message = "provider mint response was not an object"
		return s, nil
	}
	field := "name"
	if r.Provider == "openai" {
		field = "value"
		s.Expiry = fields["expires_at"]
	}
	if json.Unmarshal(fields[field], &s.Token) != nil {
		s.Token = nil
	}
	return s, nil
}

func providerError(raw []byte) (string, string) {
	var response row
	if json.Unmarshal(raw, &response) != nil {
		response = nil
	}
	detail := value[row](response["error"])
	code := ""
	for _, key := range []any{detail["code"], detail["status"], response["code"]} {
		if key != nil && key != "" && key != false && key != float64(0) {
			code = value[string](key)
			break
		}
	}
	message := value[string](detail["message"])
	if message == "" {
		message = value[string](response["message"])
	}
	if message == "" {
		runes := []rune(string(raw))
		message = string(runes[:min(500, len(runes))])
	}
	return code, strings.ToLower(message)
}
