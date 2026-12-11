package main

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"
)

// daemon is a running cmd/parityd: the Go draft under test, reached over loopback HTTP only.
type daemon struct {
	base   string
	cmd    *exec.Cmd
	client *http.Client
	stderr *bytes.Buffer
}

// buildDaemon compiles cmd/parityd into dir. overlay, when set, is a `go build -overlay`
// file: a mutant is built this way, so the working tree never changes.
func buildDaemon(ctx context.Context, t tree, dir, overlay string) (string, error) {
	binary := filepath.Join(dir, "parityd")
	args := []string{"build", "-o", binary}
	if overlay != "" {
		args = append(args, "-overlay", overlay)
	}
	cmd := exec.CommandContext(ctx, "go", append(args, "./cmd/parityd")...)
	cmd.Dir = t.path(goDir)
	if out, err := cmd.CombinedOutput(); err != nil {
		return "", fmt.Errorf("go build ./cmd/parityd: %w\n%s", err, bytes.TrimSpace(out))
	}
	return binary, nil
}

// credentialVariables never reach the daemon: a parity run has nothing to reach production with.
var credentialVariables = []string{"GOOGLE_APPLICATION_CREDENTIALS", "SERVICE_ACCOUNT_JSON", "FIREBASE_AUTH_CREDENTIALS_PATH"}

func cleanEnvironment() []string {
	var env []string
	for _, entry := range os.Environ() {
		name, _, _ := strings.Cut(entry, "=")
		drop := false
		for _, credential := range credentialVariables {
			drop = drop || name == credential
		}
		if !drop {
			env = append(env, entry)
		}
	}
	return env
}

// startDaemon launches the binary on a kernel-chosen loopback port and waits for the line
// that names it.
func startDaemon(ctx context.Context, binary, emulatorHost, stubURL string, lanes []string) (*daemon, error) {
	args := []string{"-listen", "127.0.0.1:0", "-firestore-emulator", emulatorHost}
	for _, lane := range lanes {
		args = append(args, "-provider", lane+"="+stubURL)
	}
	cmd := exec.CommandContext(ctx, binary, args...)
	cmd.Env = cleanEnvironment()
	d := &daemon{cmd: cmd, client: &http.Client{Timeout: 90 * time.Second}, stderr: &bytes.Buffer{}}
	cmd.Stderr = d.stderr
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		return nil, err
	}
	if err := cmd.Start(); err != nil {
		return nil, err
	}
	listening := make(chan string, 1)
	go func() {
		scanner := bufio.NewScanner(stdout)
		for scanner.Scan() {
			if fields := strings.Fields(scanner.Text()); len(fields) >= 3 && fields[0] == "PARITYD" && fields[1] == "LISTEN" {
				listening <- fields[2]
			}
		}
		close(listening)
	}()
	select {
	case base, ok := <-listening:
		if !ok || base == "" {
			return nil, fmt.Errorf("parityd exited before listening: %w\n%s", d.stop(), d.stderr.String())
		}
		d.base = base
		return d, nil
	case <-time.After(60 * time.Second):
		return nil, fmt.Errorf("parityd did not listen within 60s: %w\n%s", d.stop(), d.stderr.String())
	}
}

func (d *daemon) stop() error {
	if d.cmd.Process == nil {
		return nil
	}
	if err := d.cmd.Process.Kill(); err != nil && !errors.Is(err, os.ErrProcessDone) {
		return err
	}
	var exit *exec.ExitError
	if err := d.cmd.Wait(); err != nil && !errors.As(err, &exit) {
		return err
	}
	return nil
}

// control calls one of the daemon's test routes.
func (d *daemon) control(ctx context.Context, method, path string, body, into any) error {
	var payload io.Reader
	if body != nil {
		data, err := json.Marshal(body)
		if err != nil {
			return err
		}
		payload = bytes.NewReader(data)
	}
	req, err := http.NewRequestWithContext(ctx, method, d.base+path, payload)
	if err != nil {
		return err
	}
	resp, err := d.client.Do(req)
	if err != nil {
		return fmt.Errorf("parityd %s: %w", path, err)
	}
	raw, err := readBody(resp)
	if err != nil {
		return fmt.Errorf("parityd %s: %w", path, err)
	}
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("parityd %s: status %d: %.300s", path, resp.StatusCode, raw)
	}
	if into == nil {
		return nil
	}
	return decodeJSON(raw, into)
}

// transportHeaders are set by the HTTP stack, not by the unit, on either runtime.
var transportHeaders = map[string]bool{
	"content-length": true, "content-encoding": true, "vary": true, "date": true, "server": true,
	"connection": true, "transfer-encoding": true, "keep-alive": true,
}

// send delivers a case's `when` to the unit and returns what came back.
func (d *daemon) send(ctx context.Context, w when) (status int, headers map[string]string, body any, err error) {
	target := d.base + w.Path
	if len(w.Query) > 0 {
		pairs := make([]string, 0, len(w.Query))
		for _, pair := range w.Query {
			pairs = append(pairs, queryEscape(pair[0])+"="+queryEscape(pair[1]))
		}
		target += "?" + strings.Join(pairs, "&")
	}
	payload, isJSON, err := w.payload()
	if err != nil {
		return 0, nil, nil, err
	}
	req, err := http.NewRequestWithContext(ctx, w.Method, target, payload)
	if err != nil {
		return 0, nil, nil, err
	}
	for _, pair := range w.Headers {
		req.Header.Add(pair[0], pair[1])
	}
	if isJSON && req.Header.Get("Content-Type") == "" {
		req.Header.Set("Content-Type", "application/json")
	}
	resp, err := d.client.Do(req)
	if err != nil {
		return 0, nil, nil, err
	}
	raw, err := readBody(resp)
	if err != nil {
		return 0, nil, nil, err
	}
	headers = map[string]string{}
	for name, values := range resp.Header {
		if lower := strings.ToLower(name); !transportHeaders[lower] {
			headers[lower] = strings.Join(values, ", ")
		}
	}
	switch {
	case len(raw) == 0:
	case strings.Contains(resp.Header.Get("Content-Type"), "json"):
		if err = decodeJSON(raw, &body); err != nil {
			return 0, nil, nil, fmt.Errorf("response says JSON but is not: %w", err)
		}
	default:
		body = map[string]any{"$text": string(raw)}
	}
	return resp.StatusCode, headers, body, nil
}

// queryEscape percent-encodes a query component the way Python's client does.
func queryEscape(text string) string {
	const upper = "0123456789ABCDEF"
	var b strings.Builder
	for i := range len(text) {
		c := text[i]
		switch {
		case c >= 'a' && c <= 'z', c >= 'A' && c <= 'Z', c >= '0' && c <= '9', c == '-', c == '_', c == '.', c == '~':
			b.WriteByte(c)
		default:
			b.WriteByte('%')
			b.WriteByte(upper[c>>4])
			b.WriteByte(upper[c&15])
		}
	}
	return b.String()
}

func (w when) payload() (io.Reader, bool, error) {
	hasJSON := len(w.JSON) > 0 && string(w.JSON) != "null"
	switch {
	case w.Text != nil && (hasJSON || w.Body != nil), w.Body != nil && hasJSON:
		return nil, false, fmt.Errorf("when.text, when.body and when.json are mutually exclusive")
	case w.Text != nil:
		return strings.NewReader(*w.Text), false, nil
	case w.Body != nil:
		return strings.NewReader(*w.Body), false, nil
	case hasJSON:
		return bytes.NewReader(w.JSON), true, nil
	default:
		return nil, false, nil
	}
}
