package gatewayproviders

import (
	"bufio"
	"context"
	"io"
	"strings"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/gateway"
	"github.com/BasedHardware/omi/backend-go/internal/api/gateway/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type events struct {
	reader       *bufio.Scanner
	body         io.ReadCloser
	onCloseError func()
	cancel       context.CancelFunc
	first        *string
}

// OpenChat waits for the first event before letting the shell commit a 200.
func (c *Client) OpenChat(ctx context.Context, call apix.Call, step gateway.Step, cred gateway.Credentials, timeout time.Duration) (gateway.EventStream, *rules.ProviderFault) {
	opts, _ := step.Request.Get("stream_options")
	if opts.Kind != rules.KindObject {
		opts = rules.Value{Kind: rules.KindObject}
	}
	step.Request = step.Request.With("stream_options", opts.With("include_usage", rules.Value{Kind: rules.KindBool, Bool: true}))
	// Only opening the response and reading the first event share the lane
	// budget. The parent still enforces disconnects and the stream limit.
	opening, endOpening := context.WithTimeout(ctx, timeout)
	defer endOpening()
	ctx, stop := context.WithCancelCause(apix.StreamContext(ctx))
	cancel := func() { stop(context.Canceled) }
	disarm := context.AfterFunc(opening, func() { stop(context.Cause(opening)) })
	defer disarm()
	response, fault := c.dispatch(ctx, call, "/chat/completions", step, cred)
	if fault != nil {
		cancel()
		return nil, fault
	}
	// The response stays here until the first event can be handed to the caller.
	transferred := false
	defer func() {
		if !transferred {
			cancel()
			if err := response.Body.Close(); err != nil && c.onCloseError != nil {
				c.onCloseError()
			}
		}
	}()
	e := &events{reader: bufio.NewScanner(response.Body), body: response.Body, cancel: cancel, onCloseError: c.onCloseError}
	if response.StatusCode < 200 || response.StatusCode >= 300 {
		_, fault = c.readResponse(ctx, response, cred.Mode == gateway.BYOK)
		return nil, fault
	}
	e.reader.Buffer(nil, 1<<20)
	first, err := e.Next()
	if !disarm() || opening.Err() != nil {
		return nil, transportFault(opening, opening.Err())
	}
	if err != nil {
		fault = transportFault(ctx, err)
		return nil, fault
	}
	transferred = true
	e.first = &first
	return e, nil
}

func (e *events) Close() {
	e.cancel()
	if err := e.body.Close(); err != nil && e.onCloseError != nil {
		e.onCloseError()
	}
}

func (e *events) Next() (string, error) {
	if e.first != nil {
		data := *e.first
		e.first = nil
		return data, nil
	}
	var lines []string
	size := 0
	for e.reader.Scan() {
		line := e.reader.Text()
		if line == "" {
			if len(lines) > 0 {
				return strings.Join(lines, "\n"), nil
			}
			size = 0
			continue
		}
		size += len(line) + 1
		if size > 1<<20 {
			return "", bufio.ErrTooLong
		}
		if data, ok := strings.CutPrefix(line, "data:"); ok {
			lines = append(lines, strings.TrimLeft(data, " \t"))
		}
	}
	if err := e.reader.Err(); err != nil {
		return "", err
	}
	if len(lines) > 0 {
		return strings.Join(lines, "\n"), nil
	}
	return "", io.ErrUnexpectedEOF
}
