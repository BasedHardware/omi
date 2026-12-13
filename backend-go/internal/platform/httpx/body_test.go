package httpx

import (
	"context"
	"errors"
	"io"
	"net/http"
	"strings"
	"testing"
)

type failingBody struct{ readErr, closeErr error }

func (b failingBody) Read([]byte) (int, error) { return 0, b.readErr }
func (b failingBody) Close() error             { return b.closeErr }
func (b failingBody) RoundTrip(*http.Request) (*http.Response, error) {
	return &http.Response{StatusCode: http.StatusOK, Body: b}, nil
}

func TestResponseBodyTransportCause(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name string
		body failingBody
		out  any
		want error
	}{
		{"decode", failingBody{readErr: context.Canceled}, new(string), context.Canceled},
		{"drain", failingBody{readErr: context.DeadlineExceeded}, nil, context.DeadlineExceeded},
		{"close", failingBody{readErr: io.EOF, closeErr: context.Canceled}, nil, context.Canceled},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()
			c := Client{base: "https://example.com", http: &http.Client{Transport: tc.body}}
			f := c.Do(t.Context(), Request{Out: tc.out})
			if f == nil || f.Kind != FaultTransport || !errors.Is(f.Cause(), tc.want) || strings.Contains(f.String(), tc.want.Error()) {
				t.Fatalf("fault=%v cause=%v", f, f.Cause())
			}
		})
	}
}
