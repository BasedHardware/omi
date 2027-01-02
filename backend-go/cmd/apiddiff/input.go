package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/netip"
	"net/url"
	"os"
	"path"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/apiddiff"
)

func localBase(raw string) (string, error) {
	u, err := url.Parse(raw)
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.User != nil || u.RawQuery != "" || u.ForceQuery || strings.Contains(raw, "#") || (u.Path != "" && u.Path != "/") {
		return "", errors.New("expected an explicit loopback HTTP(S) origin")
	}
	host := u.Hostname()
	if strings.EqualFold(host, "localhost") {
		host = "127.0.0.1"
	}
	addr, err := netip.ParseAddr(host)
	if err != nil || !addr.IsLoopback() || addr.Zone() != "" {
		return "", errors.New("only loopback addresses and localhost are allowed")
	}
	if strings.HasSuffix(u.Host, ":") {
		return "", errors.New("empty port")
	}
	if u.Port() != "" {
		port, e := strconv.ParseUint(u.Port(), 10, 16)
		if e != nil || port == 0 {
			return "", errors.New("invalid port")
		}
		host = netip.AddrPortFrom(addr, uint16(port)).String()
	} else if addr.Is6() {
		host = "[" + host + "]"
	}
	return u.Scheme + "://" + host, nil
}

type requestCase struct {
	Method  string            `json:"method"`
	Path    string            `json:"path"`
	Query   map[string]string `json:"query"`
	Headers map[string]string `json:"headers"`
	route   int

	// Only shared-state mode sets these.
	media   string
	payload []byte
}

func load(file string, stdin io.Reader) ([]byte, error) {
	if file == "-" {
		return io.ReadAll(stdin)
	}
	root, err := os.OpenRoot(filepath.Dir(file))
	if err != nil {
		return nil, err
	}
	data, readErr := root.ReadFile(filepath.Base(file))
	return data, errors.Join(readErr, root.Close())
}

// parseCases reads a JSON array or JSONL. An unknown field is an error, so a shared-state case
// is refused in the default mode.
func parseCases[C any](data []byte) ([]C, error) {
	data = bytes.TrimSpace(data)
	d := json.NewDecoder(bytes.NewReader(data))
	d.DisallowUnknownFields()
	var cases []C
	if bytes.HasPrefix(data, []byte("[")) {
		if err := d.Decode(&cases); err != nil {
			return nil, err
		}
		if d.Decode(new(any)) != io.EOF {
			return nil, errors.New("trailing case data")
		}
	} else {
		for {
			var c C
			err := d.Decode(&c)
			if errors.Is(err, io.EOF) {
				break
			}
			if err != nil {
				return nil, err
			}
			cases = append(cases, c)
		}
	}
	if len(cases) == 0 {
		return nil, errors.New("no cases")
	}
	return cases, nil
}

// Register even excluded patterns so a broader wildcard cannot admit them.
func register(mux *http.ServeMux, pattern string) (err error) {
	defer func() {
		if recover() != nil {
			err = errors.New("invalid or conflicting manifest pattern")
		}
	}()
	if !strings.HasPrefix(pattern, "/") || strings.HasSuffix(pattern, "/") && pattern != "/" {
		return errors.New("invalid route path")
	}
	if pattern == "/" {
		pattern = "/{$}"
	}
	mux.Handle(pattern, http.NotFoundHandler())
	return nil
}

func validate(routes []apiddiff.Route, cases []requestCase) error {
	return match(routes, cases, []string{http.MethodGet, http.MethodHead}, apiddiff.Route.Eligible)
}

func match(routes []apiddiff.Route, cases []requestCase, methods []string, eligible func(apiddiff.Route) bool) error {
	matchers := map[string]*http.ServeMux{}
	for _, method := range methods {
		matchers[method] = http.NewServeMux()
	}
	index := map[string]int{}
	for i, r := range routes {
		if mux := matchers[r.Method]; mux != nil {
			if err := register(mux, r.Path); err != nil {
				return fmt.Errorf("route %d: %w", i+1, err)
			}
			pattern := r.Path
			if pattern == "/" {
				pattern = "/{$}"
			}
			index[r.Method+pattern] = i
		}
	}
	for i, c := range cases {
		mux := matchers[c.Method]
		if mux == nil || !safePath(c.Path) || !safeHeaders(c.Headers) {
			return fmt.Errorf("case %d: unsafe method, path or headers", i+1)
		}
		_, pattern := mux.Handler(&http.Request{Method: c.Method, URL: &url.URL{Path: c.Path}})
		j, ok := index[c.Method+pattern]
		if !ok || !eligible(routes[j]) {
			return fmt.Errorf("case %d: no eligible route", i+1)
		}
		cases[i].route = j
	}
	return nil
}

func safePath(p string) bool {
	return strings.HasPrefix(p, "/") && path.Clean(p) == p && !strings.ContainsAny(p, "?#%\\{}") && !strings.ContainsFunc(p, func(r rune) bool { return r < 32 || r == 127 })
}

func safeHeaders(headers map[string]string) bool {
	seen := map[string]bool{}
	for k, v := range headers {
		name := http.CanonicalHeaderKey(k)
		if seen[name] || !headerName.MatchString(name) || badValue.MatchString(v) {
			return false
		}
		seen[name] = true
		switch name {
		case "Host", "Connection", "Upgrade", "Transfer-Encoding", "Content-Length", "X-Http-Method-Override", "X-Method-Override", "X-Http-Method", "X-Original-Url", "X-Rewrite-Url":
			return false
		}
	}
	return true
}

var headerName = regexp.MustCompile("^[a-zA-Z0-9!#$%&'*+.^_`|~-]+$")
var badValue = regexp.MustCompile(`[\x00-\x08\x0a-\x1f\x7f]`)
