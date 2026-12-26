package chatextrasstore

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"strconv"
	"strings"
	"time"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// RequestID assigns each embedding group its own stable gateway request id.
func (*ChatGateway) RequestID(raw string, group int) string {
	raw = strings.ToLower(strings.TrimSpace(raw))
	id, err := uuid.Parse(raw)
	if err != nil || id.String() != raw {
		id = uuid.New()
	}
	if group > 0 {
		id = uuid.NewSHA1(id, []byte("desktop-embedding-batch-"+strconv.Itoa(group)))
	}
	return id.String()
}

func (g *ChatGateway) proxyRequest(ctx context.Context, c apix.Call, r chatextras.ProxyRequest) (*http.Request, error) {
	endpoint := g.endpoint
	if r.Embedding {
		endpoint = strings.TrimSuffix(endpoint, "/chat/completions") + "/embeddings"
	}
	data, err := json.Marshal(r.Payload)
	if err != nil {
		return nil, err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint, bytes.NewReader(data))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Authorization", "Bearer "+g.token)
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("X-Omi-Service-Caller", "backend")
	req.Header.Set("X-Omi-User-Uid", c.Tenant())
	req.Header.Set("X-Omi-LLM-Feature", "desktop_proactivity")
	req.Header.Set("X-Omi-App-Platform", "desktop")
	req.Header.Set("X-Omi-Request-Id", r.ID)
	req.Header.Set("X-Omi-Lane", r.Lane)
	req.Header.Set("X-Omi-Client-Platform", r.Platform)
	if r.Flex {
		req.Header.Set("X-Omi-Background-Flex-Budget-Ms", "55000")
	}
	return req, c.Err()
}

// Proxy does not fall back to a direct provider on a failed managed request.
func (g *ChatGateway) Proxy(ctx context.Context, c apix.Call, r chatextras.ProxyRequest, receive func([]byte) error) (status int, body []byte, runErr error) {
	deadline, cancel := context.WithTimeout(ctx, 75*time.Second)
	defer cancel()
	select {
	case g.slots <- struct{}{}:
		defer func() { <-g.slots }()
	case <-deadline.Done():
		return 0, nil, deadline.Err()
	}
	req, err := g.proxyRequest(deadline, c, r)
	if err != nil {
		return 0, nil, err
	}
	client := http.Client{CheckRedirect: g.client.CheckRedirect}
	res, err := client.Do(req)
	if err != nil {
		return 0, nil, err
	}
	defer func() {
		if e := res.Body.Close(); e != nil && runErr == nil {
			runErr = errGateway
		}
	}()
	status = res.StatusCode
	if receive != nil && status < 400 {
		return status, nil, proxyEvents(res.Body, receive)
	}
	const limit = 16 << 20
	body, err = io.ReadAll(io.LimitReader(res.Body, limit+1))
	if len(body) > limit {
		return 0, nil, errGateway
	}
	return status, body, err
}

func proxyEvents(body io.Reader, receive func([]byte) error) error {
	scanner := bufio.NewScanner(body)
	scanner.Buffer(nil, 16<<20)
	for scanner.Scan() {
		if data, ok := bytes.CutPrefix(bytes.TrimSpace(scanner.Bytes()), []byte("data:")); ok {
			if err := receive(bytes.TrimSpace(data)); err != nil {
				return err
			}
		}
	}
	return scanner.Err()
}
