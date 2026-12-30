package chatextras

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"math"
	"strconv"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

var errReply = errors.New("invalid chat reply")

func tokenCount(v any) (int64, error) {
	switch n := v.(type) {
	case nil:
		return 0, nil
	case bool:
		if n {
			return 1, nil
		}
		return 0, nil
	case json.Number:
		if i, err := n.Int64(); err == nil {
			return i, nil
		}
		if f, err := n.Float64(); err == nil && f >= math.MinInt64 && f < math.MaxInt64 {
			return int64(f), nil
		}
	case []any:
		if len(n) == 0 {
			return 0, nil
		}
	case object:
		if len(n) == 0 {
			return 0, nil
		}
	case string:
		if n == "" {
			return 0, nil
		}
		return strconv.ParseInt(strings.TrimSpace(n), 10, 64)
	}
	return 0, errReply
}

// ChatUsage is the first gateway usage report for an accepted completion.
type ChatUsage struct {
	Plan                  string
	Input, Output, Cached int64
}

func (p ManagedChat) account(ctx context.Context, c apix.Call, plan string, usage object) error {
	input, err := tokenCount(usage["prompt_tokens"])
	if err != nil {
		return err
	}
	output, err := tokenCount(usage["completion_tokens"])
	if err != nil {
		return err
	}
	cached := int64(0)
	raw := asObject(usage["prompt_tokens_details"])["cached_tokens"]
	if raw == true {
		cached = max(0, min(1, input))
	} else if n, ok := raw.(json.Number); ok {
		if i, e := n.Int64(); e == nil {
			cached = max(0, min(i, input))
		}
	}
	return p.Store.Tokens(ctx, c, ChatUsage{Plan: plan, Input: max(0, input-cached), Output: output, Cached: cached})
}

type streamUsage struct {
	buf      []byte
	recorded bool
}

// Python meters just the first complete SSE usage object, even across reads.
func (s *streamUsage) observe(chunk []byte) (object, bool, error) {
	if s.recorded {
		return nil, false, nil
	}
	if len(s.buf)+len(chunk) > 16<<20 {
		return nil, false, errReply
	}
	prev := max(0, len(s.buf)-1)
	s.buf = append(s.buf, chunk...)
	for {
		i := bytes.Index(s.buf[prev:], []byte("\n\n"))
		if i < 0 {
			return nil, false, nil
		}
		frame := s.buf[:prev+i]
		s.buf = s.buf[prev+i+2:]
		prev = 0
		frame = bytes.ReplaceAll(frame, []byte("\r\n"), []byte("\n"))
		var lines [][]byte
		for line := range bytes.SplitSeq(bytes.ReplaceAll(frame, []byte("\r"), []byte("\n")), []byte("\n")) {
			if data, ok := bytes.CutPrefix(line, []byte("data:")); ok {
				lines = append(lines, bytes.TrimSpace(data))
			}
		}
		var event object
		if decode(bytes.Join(lines, []byte("\n")), &event, false) {
			if usage := asObject(event["usage"]); usage != nil {
				s.recorded = true
				s.buf = nil
				return usage, true, nil
			}
		}
	}
}

func sendChunk(w apix.StreamWriter, chunk []byte) error {
	if _, err := w.Write(chunk); err != nil {
		return err
	}
	return w.Flush()
}

func (p ManagedChat) stream(r GatewayRequest, execution string) func(context.Context, apix.Call, apix.StreamWriter) error {
	return func(ctx context.Context, c apix.Call, w apix.StreamWriter) error {
		var meter streamUsage
		var writeErr error
		accepted := func(live apix.Call) error {
			ledger, cancel := context.WithTimeout(context.WithoutCancel(ctx), 10*time.Second)
			defer cancel()
			return p.Store.Question(ledger, apix.AccountingCall(ledger, live), execution, r.Platform, r.Plan)
		}
		receive := func(live apix.Call, chunk []byte) error {
			usage, found, err := meter.observe(chunk)
			if err != nil {
				return err
			}
			if found {
				ledger, cancel := context.WithTimeout(context.WithoutCancel(ctx), 10*time.Second)
				defer cancel()
				if err = p.account(ledger, apix.AccountingCall(ledger, live), r.Plan, usage); err != nil {
					return err
				}
			}
			writeErr = sendChunk(w, chunk)
			return writeErr
		}
		err := p.Gateway.Run(ctx, c, r, accepted, receive)
		if err == nil || writeErr != nil || c.Err() != nil {
			return err
		}
		return upstreamFailure(w)
	}
}

func upstreamFailure(w apix.StreamWriter) error {
	const failure = `data: {"error":{"message":"Upstream provider error","type":"server_error","code":502}}` + "\n\n"
	if err := sendChunk(w, []byte(failure)); err != nil {
		return err
	}
	return sendChunk(w, []byte("data: [DONE]\n\n"))
}
