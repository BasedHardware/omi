package chatextrasstore

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"strconv"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/chatextras"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

// Messages serves the explicitly selected direct Anthropic route.
type Messages struct {
	Key       string
	Clock     clock.Clock
	Transport http.RoundTripper
}

func retryMessages(res *http.Response) bool {
	switch res.Header.Get("X-Should-Retry") {
	case "true":
		return true
	case "false":
		return false
	}
	return res.StatusCode == http.StatusRequestTimeout || res.StatusCode == http.StatusConflict || res.StatusCode == http.StatusTooManyRequests || res.StatusCode >= http.StatusInternalServerError
}

func (m Messages) post(ctx context.Context, c apix.Call, body []byte) (*http.Response, error) {
	client := http.Client{Timeout: 120 * time.Second, Transport: m.Transport, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	delay := 500 * time.Millisecond
	for attempt := range 2 {
		if attempt > 0 {
			select {
			case <-m.Clock.After(delay):
			case <-ctx.Done():
				return nil, ctx.Err()
			}
		}
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, "https://api.anthropic.com/v1/messages", bytes.NewReader(body))
		if err != nil {
			return nil, err
		}
		req.Header.Set("X-Api-Key", m.Key)
		req.Header.Set("Anthropic-Version", "2023-06-01")
		req.Header.Set("Content-Type", "application/json")
		if err = c.Err(); err != nil {
			return nil, err
		}
		res, err := client.Do(req)
		if err != nil {
			continue
		}
		if res.StatusCode >= 200 && res.StatusCode < 300 {
			return res, nil
		}
		if e := res.Body.Close(); e != nil || !retryMessages(res) {
			return nil, errGateway
		}
		delay = m.retryDelay(res.Header)
	}
	return nil, errGateway
}

// Run sends one Messages request. A stream delivers one JSON event per callback.
func (m Messages) Run(ctx context.Context, c apix.Call, r chatextras.GatewayRequest, accepted func(apix.Call) error, receive func(apix.Call, []byte) error) (runErr error) {
	body, err := json.Marshal(r.Body)
	if err != nil {
		return err
	}
	res, err := m.post(ctx, c, body)
	if err != nil {
		return err
	}
	defer func() {
		if e := res.Body.Close(); e != nil && runErr == nil {
			runErr = errGateway
		}
	}()
	if r.Streaming {
		if err = accepted(c); err != nil {
			return err
		}
		return messagesEvents(c, res.Body, receive)
	}
	const limit = 16 << 20
	raw, err := io.ReadAll(io.LimitReader(res.Body, limit+1))
	if err != nil || len(raw) > limit {
		return errGateway
	}
	return receive(c, raw)
}

func messagesEvents(c apix.Call, body io.Reader, receive func(apix.Call, []byte) error) error {
	const limit = 16 << 20
	scanner := bufio.NewScanner(body)
	scanner.Buffer(nil, limit)
	var data []byte
	for scanner.Scan() {
		line := scanner.Bytes()
		if v, ok := bytes.CutPrefix(line, []byte("data:")); ok {
			if len(data)+len(v) > limit {
				return errGateway
			}
			data = append(data, v...)
			data = append(data, '\n')
		} else if len(line) == 0 && len(data) > 0 {
			if err := receive(c, data); err != nil {
				return err
			}
			data = data[:0]
		}
	}
	return scanner.Err()
}

func (m Messages) retryDelay(h http.Header) time.Duration {
	if n, e := strconv.ParseFloat(h.Get("Retry-After-Ms"), 64); e == nil && n > 0 && n <= 60000 {
		return time.Duration(n * float64(time.Millisecond))
	}
	raw := h.Get("Retry-After")
	if n, e := strconv.ParseFloat(raw, 64); e == nil && n > 0 && n <= 60 {
		return time.Duration(n * float64(time.Second))
	}
	if t, e := http.ParseTime(raw); e == nil {
		if d := t.Sub(m.Clock.Now()); d > 0 && d <= time.Minute {
			return d
		}
	}
	return 500 * time.Millisecond
}
