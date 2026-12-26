package httpx

import (
	"context"
	"errors"
	"io"
	"net/http"
	"strings"
	"testing"
	"testing/iotest"
)

type failingBody struct {
	io.Reader
	closeErr error
}

func (b failingBody) Close() error { return b.closeErr }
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
		{"decode", failingBody{Reader: iotest.ErrReader(context.Canceled)}, new(string), context.Canceled},
		{"drain", failingBody{Reader: iotest.ErrReader(context.DeadlineExceeded)}, nil, context.DeadlineExceeded},
		{"both", failingBody{Reader: iotest.ErrReader(context.DeadlineExceeded), closeErr: context.Canceled}, nil, context.DeadlineExceeded},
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

func TestCompletedResponseSurvivesCloseFailure(t *testing.T) {
	t.Parallel()
	body := failingBody{Reader: strings.NewReader(`"done"`), closeErr: context.Canceled}
	c := Client{base: "https://example.com", http: &http.Client{Transport: body}}
	var out string
	if fault := c.Do(t.Context(), Request{Out: &out}); fault != nil || out != "done" {
		t.Fatalf("completed request returned %q, fault %v", out, fault)
	}
}
