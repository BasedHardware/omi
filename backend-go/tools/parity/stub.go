package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"net/url"
	"slices"
	"strings"
	"sync"
	"time"
)

// providerStub is the loopback server a Go unit's provider calls land on. It serves the
// case's given.providers rows and logs every call; a call that matches no row gets a 599
// and fails the case. It behaves as the Python recorder's stub does
// (testing/port_goldens/providers.py).
type providerStub struct {
	url    string
	server *http.Server

	mu          sync.Mutex
	rows        []providerRow
	calls       []effect
	unmatched   []string
	promptBytes int64
}

func startStub(ctx context.Context) (*providerStub, error) {
	listener, err := (&net.ListenConfig{}).Listen(ctx, "tcp", "127.0.0.1:0")
	if err != nil {
		return nil, err
	}
	s := &providerStub{url: "http://" + listener.Addr().String()}
	s.server = &http.Server{Handler: http.HandlerFunc(s.serve), ReadHeaderTimeout: 10 * time.Second}
	go func() {
		if err := s.server.Serve(listener); err != nil && !errors.Is(err, http.ErrServerClosed) {
			s.mu.Lock()
			s.unmatched = append(s.unmatched, "provider stub stopped: "+err.Error())
			s.mu.Unlock()
		}
	}()
	return s, nil
}

func (s *providerStub) close() error { return s.server.Close() }

// arm sets the rows for the next case and clears the log.
func (s *providerStub) arm(rows []providerRow) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.rows, s.calls, s.unmatched, s.promptBytes = rows, nil, nil, 0
}

// taken returns the case's call log.
func (s *providerStub) taken() (calls []effect, unmatched []string, promptBytes int64) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return append([]effect{}, s.calls...), append([]string{}, s.unmatched...), s.promptBytes
}

func (s *providerStub) serve(w http.ResponseWriter, r *http.Request) {
	raw, err := io.ReadAll(r.Body)
	if err != nil {
		http.Error(w, "read", http.StatusBadRequest)
		return
	}
	status, payload := s.answer(r.Method, r.URL.Path, r.URL.Query(), raw)
	data, err := json.Marshal(payload)
	if err != nil {
		http.Error(w, "marshal", http.StatusInternalServerError)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	if _, err := w.Write(data); err != nil {
		return
	}
}

func (s *providerStub) answer(method, path string, query url.Values, raw []byte) (int, any) {
	s.mu.Lock()
	defer s.mu.Unlock()
	for _, row := range s.rows {
		if !rowMatches(row, method, path, query, raw) {
			continue
		}
		s.calls = append(s.calls, effect{Lane: row.Lane, Method: method, Path: path, BodySHA256: bodyDigest(raw)})
		if strings.HasPrefix(row.Lane, "llm.") {
			s.promptBytes += promptBytes(raw)
		}
		status := row.Respond.Status
		if status == 0 {
			status = http.StatusOK
		}
		payload := row.Respond.JSON
		if payload == nil {
			payload = map[string]any{}
		}
		return status, payload
	}
	s.unmatched = append(s.unmatched, method+" "+path)
	return 599, map[string]string{"error": "parity: no given.providers row matches this call"}
}

// rowMatches is the Python stub's rule: every field a row names must hold, and a field it
// leaves out matches anything. A query parameter matches when one of its values is the
// row's; the log keeps the path without the query, so two pages of one call are one effect
// repeated.
func rowMatches(row providerRow, method, path string, query url.Values, raw []byte) bool {
	if row.Match.Path != "" && row.Match.Path != path {
		return false
	}
	if row.Match.Method != "" && row.Match.Method != method {
		return false
	}
	for _, needle := range row.Match.BodyContains {
		if !bytes.Contains(raw, []byte(needle)) {
			return false
		}
	}
	for _, fields := range []map[string]string{row.Match.Query, row.Match.QueryContains} {
		for name, value := range fields {
			if !slices.Contains(query[name], value) {
				return false
			}
		}
	}
	return true
}

// bodyDigest hashes a body's compact canonical JSON (sorted keys), or its raw bytes when it
// is not JSON, so a client's whitespace and key order do not make two effects differ.
func bodyDigest(raw []byte) string {
	var value any
	canonical := raw
	if err := decodeJSON(raw, &value); err == nil {
		if data, err := marshalCompact(value); err == nil {
			canonical = data
		}
	}
	sum := sha256.Sum256(canonical)
	return hex.EncodeToString(sum[:])
}

// marshalCompact is Python's json.dumps(sort_keys=True, separators=(",", ":"),
// ensure_ascii=False): Go sorts map keys already; HTML escaping is turned off to match.
func marshalCompact(value any) ([]byte, error) {
	var buf bytes.Buffer
	enc := json.NewEncoder(&buf)
	enc.SetEscapeHTML(false)
	if err := enc.Encode(value); err != nil {
		return nil, err
	}
	return bytes.TrimRight(buf.Bytes(), "\n"), nil
}

// promptBytes counts the UTF-8 bytes of every string value in a JSON request body: what
// both runtimes can count identically without a tokenizer.
func promptBytes(raw []byte) int64 {
	var value any
	if err := decodeJSON(raw, &value); err != nil {
		return int64(len(raw))
	}
	var walk func(node any) int64
	walk = func(node any) int64 {
		var total int64
		switch v := node.(type) {
		case string:
			return int64(len(v))
		case map[string]any:
			for _, child := range v {
				total += walk(child)
			}
		case []any:
			for _, child := range v {
				total += walk(child)
			}
		}
		return total
	}
	return walk(value)
}
