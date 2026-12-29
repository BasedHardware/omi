// Package redisx is a small Redis client for the commands backend-go needs: plain RESP2
// over TCP, a bounded connection pool, and failures typed so that nothing from the server's
// message reaches a log.
//
// It speaks to the same Redis the Python backend uses (REDIS_DB_HOST/PORT/PASSWORD, user
// "default"), over plain TCP unless Config.TLS is set (REDIS_DB_TLS, see TLSFromEnv). It is not a general client: no cluster, no RESP3, and pub/sub only as
// one channel per dedicated connection (Subscribe).
package redisx

import (
	"bufio"
	"bytes"
	"context"
	"crypto/tls"
	"crypto/x509"
	"encoding/pem"
	"errors"
	"fmt"
	"io/fs"
	"net"
	"os"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

// ErrorKind says what a caller can do about a failed call. The set is closed.
type ErrorKind uint8

// The error kinds.
const (
	// KindTransient means the call may succeed later: the server is temporarily unavailable
	// or no complete reply arrived.
	// The server may have applied a write.
	KindTransient ErrorKind = iota + 1
	// KindRejected means the server answered with an error reply; repeating will fail the
	// same way.
	KindRejected
)

// CallError is a failed call. Code is the server's error code word ("WRONGTYPE") for
// a server reply, or a fixed name for a local failure. It carries nothing else from the server.
type CallError struct {
	Kind  ErrorKind
	Code  string
	cause error
}

func (e *CallError) Error() string { return "redisx: " + e.Code }

// Unwrap returns the transport cause (a context error, a net.Error), never server text.
func (e *CallError) Unwrap() error { return e.cause }

// Config says where Redis is and how the pool behaves.
type Config struct {
	// Addr is host:port.
	Addr string
	// Username and Password authenticate with AUTH when Password is set. Python's client uses
	// the user "default".
	Username string
	Password string
	// DialTimeout bounds connecting and authenticating. Default 2 s.
	DialTimeout time.Duration
	// CallTimeout bounds one call when the caller's context has no earlier deadline.
	// Default 5 s.
	CallTimeout time.Duration
	// MaxActive bounds open connections; a caller over it waits for one or for its context.
	// Default 32.
	MaxActive int
	// MaxIdle bounds connections kept open between calls. Default 8.
	MaxIdle int
	// MaxSubscriptions bounds open Subscribe connections, which sit outside the call pool so
	// a long poll never holds a call slot. A Subscribe over it waits for one or its context.
	// Default 256.
	MaxSubscriptions int
	// TLS dials every connection over verified TLS 1.2+, checking the certificate against
	// the Addr host. Off by default: plain TCP.
	TLS bool
	// TLSCA is an inline PEM bundle or the path of one. When TLS is on it replaces the
	// system roots. New fails if it cannot be read or holds no certificate.
	TLSCA string
}

const pemMarker = "-----BEGIN CERTIFICATE-----"

// TLSFromEnv reads Python's REDIS_DB_TLS and REDIS_DB_TLS_CA_CERT. On is 1, true, yes or
// on; off is unset, blank, 0, false, no or off (any case). Anything else is an error, so a
// typo never dials plain TCP.
func TLSFromEnv(getenv func(string) string) (enabled bool, ca string, err error) {
	switch v := strings.ToLower(strings.TrimSpace(getenv("REDIS_DB_TLS"))); v {
	case "1", "true", "yes", "on":
		return true, strings.TrimSpace(getenv("REDIS_DB_TLS_CA_CERT")), nil
	case "", "0", "false", "no", "off":
		return false, "", nil
	default:
		return false, "", fmt.Errorf("redisx: REDIS_DB_TLS must be 1/true/yes/on or 0/false/no/off, got %q", v)
	}
}

// Client is a pooled Redis connection. It is safe for concurrent use.
type Client struct {
	cfg    Config
	dialer net.Dialer
	tls    *tls.Config // nil dials plain TCP.
	slots  chan struct{}
	subs   chan struct{}
	idle   chan *conn
	closed chan struct{}
	poolMu sync.Mutex // Serializes shutdown with returning idle connections.
	// closeFailures counts surplus connections whose Close failed after a good call.
	closeFailures atomic.Int64
}

type conn struct {
	nc      net.Conn
	r       *bufio.Reader
	w       *bufio.Writer
	discard bool // A completed reply must survive a failed deadline reset.
}

// New returns a client. It does not connect until the first call.
func New(cfg Config) (*Client, error) {
	host, _, err := net.SplitHostPort(cfg.Addr)
	if err != nil {
		return nil, errors.New("redisx: address must be host:port")
	}
	var tlsConfig *tls.Config
	if cfg.TLS {
		tlsConfig, err = clientTLS(cfg.TLSCA, host)
		if err != nil {
			return nil, err
		}
	}
	if cfg.DialTimeout <= 0 {
		cfg.DialTimeout = 2 * time.Second
	}
	if cfg.CallTimeout <= 0 {
		cfg.CallTimeout = 5 * time.Second
	}
	if cfg.MaxActive <= 0 {
		cfg.MaxActive = 32
	}
	if cfg.MaxIdle <= 0 || cfg.MaxIdle > cfg.MaxActive {
		cfg.MaxIdle = min(8, cfg.MaxActive)
	}
	if cfg.MaxSubscriptions <= 0 {
		cfg.MaxSubscriptions = 256
	}
	return &Client{
		cfg: cfg, dialer: net.Dialer{Timeout: cfg.DialTimeout}, tls: tlsConfig,
		slots: make(chan struct{}, cfg.MaxActive), subs: make(chan struct{}, cfg.MaxSubscriptions), idle: make(chan *conn, cfg.MaxIdle),
		closed: make(chan struct{}),
	}, nil
}

// clientTLS builds the TLS settings once so a bad CA fails New, not every call.
func clientTLS(tlsCA, host string) (*tls.Config, error) {
	tc := &tls.Config{MinVersion: tls.VersionTLS12, ServerName: host}
	if tlsCA != "" {
		raw, err := readCA(tlsCA)
		if err != nil {
			return nil, fmt.Errorf("redisx: read TLS CA file: %w", err)
		}
		pool, err := parseCAPool(raw)
		if err != nil {
			return nil, err
		}
		tc.RootCAs = pool
	}
	return tc, nil
}

const pemEndMarker = "-----END CERTIFICATE-----"

// parseCAPool strictly parses every PEM certificate sequentially from byte 0 and
// rejects any leading, middle, or trailing malformed/truncated PEM block rather
// than letting pem.Decode skip forward to a later valid block.
func parseCAPool(data []byte) (*x509.CertPool, error) {
	rest := bytes.TrimSpace(data)
	if len(rest) == 0 {
		return nil, errors.New("redisx: TLS CA holds no PEM certificate")
	}
	pool := x509.NewCertPool()
	for len(rest) > 0 {
		if !bytes.HasPrefix(rest, []byte(pemMarker)) {
			return nil, errors.New("redisx: TLS CA contains malformed or unexpected PEM data")
		}
		endIdx := bytes.Index(rest, []byte(pemEndMarker))
		if endIdx < 0 {
			return nil, errors.New("redisx: TLS CA contains truncated PEM certificate")
		}
		chunkEnd := endIdx + len(pemEndMarker)
		chunk := rest[:chunkEnd]
		if bytes.Contains(chunk[len(pemMarker):], []byte("-----BEGIN ")) {
			return nil, errors.New("redisx: TLS CA contains malformed or truncated PEM certificate")
		}
		block, trailing := pem.Decode(chunk)
		if block == nil || len(bytes.TrimSpace(trailing)) != 0 || block.Type != "CERTIFICATE" {
			return nil, errors.New("redisx: TLS CA contains malformed PEM certificate")
		}
		cert, err := x509.ParseCertificate(block.Bytes)
		if err != nil {
			return nil, fmt.Errorf("redisx: parse TLS CA certificate: %w", err)
		}
		pool.AddCert(cert)
		rest = bytes.TrimSpace(rest[chunkEnd:])
	}
	return pool, nil
}

// readCA returns an inline PEM as is, or reads the file it names. A single-line env var
// may carry the PEM with escaped newlines.
func readCA(ca string) ([]byte, error) {
	if !strings.Contains(ca, pemMarker) {
		return readCAFile(ca)
	}
	if !strings.Contains(ca, "\n") {
		ca = strings.ReplaceAll(ca, `\n`, "\n")
	}
	return []byte(ca), nil
}

// readCAFile splits on the final separator without lexical cleaning so trailing slashes,
// missing parent segments, and directory symlinks follow OS kernel path resolution.
func readCAFile(ca string) ([]byte, error) {
	if ca == "" {
		return nil, fs.ErrInvalid
	}
	dir, base := ".", ca
	if i := strings.LastIndexByte(ca, os.PathSeparator); i >= 0 {
		if i == 0 {
			dir = string(os.PathSeparator)
		} else {
			dir = ca[:i]
		}
		base = ca[i+1:]
	}
	if !fs.ValidPath(base) || base == "." {
		return nil, fs.ErrInvalid
	}
	return fs.ReadFile(os.DirFS(dir), base)
}

// Close closes idle connections. Calls in flight finish and then close their connection.
func (c *Client) Close() error {
	c.poolMu.Lock()
	defer c.poolMu.Unlock()
	select {
	case <-c.closed:
		return nil
	default:
	}
	close(c.closed)
	var errs []error
	for {
		select {
		case cn := <-c.idle:
			errs = append(errs, cn.nc.Close())
		default:
			return errors.Join(errs...)
		}
	}
}

// Do sends one command and reads its reply under the caller's deadline or CallTimeout,
// whichever is first.
func (c *Client) Do(ctx context.Context, args ...string) (Value, error) {
	if len(args) == 0 {
		return Value{}, &CallError{Kind: KindRejected, Code: "EMPTY"}
	}
	if err := ctx.Err(); err != nil {
		return Value{}, &CallError{Kind: KindTransient, Code: "cancelled", cause: err}
	}
	ctx, cancel := context.WithTimeout(ctx, c.cfg.CallTimeout)
	defer cancel()
	select {
	case c.slots <- struct{}{}:
	case <-ctx.Done():
		return Value{}, &CallError{Kind: KindTransient, Code: "pool_wait", cause: ctx.Err()}
	case <-c.closed:
		return Value{}, &CallError{Kind: KindTransient, Code: "closed"}
	}
	defer func() { <-c.slots }()
	// A free slot and shutdown can both be ready.
	select {
	case <-c.closed:
		return Value{}, &CallError{Kind: KindTransient, Code: "closed"}
	default:
	}
	cn, err := c.get(ctx)
	if err != nil {
		return Value{}, err
	}
	v, err := roundTrip(ctx, cn, args)
	if callErr, ok := errors.AsType[*CallError](err); err != nil && (!ok || callErr.Kind != KindRejected) {
		// The stream may hold a partial reply: never reuse it.
		return Value{}, errors.Join(transient("io", err), cn.nc.Close())
	}
	c.put(cn)
	return v, err
}

// roundTrip writes one command and reads one reply. ctx always has a deadline here; the
// socket's deadline is set from it so a stalled server cannot hold the call longer.
func roundTrip(ctx context.Context, cn *conn, args []string) (Value, error) {
	if err := ctx.Err(); err != nil {
		return Value{}, err
	}
	if deadline, ok := ctx.Deadline(); ok {
		if err := cn.nc.SetDeadline(deadline); err != nil {
			return Value{}, err
		}
	}
	// Cancellation can precede the socket deadline. Wait for a started
	// callback before the connection can be reused (including after AUTH).
	interrupted := make(chan error, 1)
	stop := context.AfterFunc(ctx, func() {
		interrupted <- cn.nc.SetDeadline(time.Unix(1, 0))
	})
	var v Value
	err := encode(cn.w, args)
	if err == nil {
		v, err = decode(cn.r, 0)
	}
	fired := !stop()
	if fired {
		interruptErr := <-interrupted
		// Both successful and rejected replies can go back to the pool.
		if callErr, ok := errors.AsType[*CallError](err); err == nil || ok && callErr.Kind == KindRejected {
			cn.discard = cn.nc.SetDeadline(time.Time{}) != nil
		} else if interruptErr != nil {
			err = errors.Join(err, interruptErr)
		}
	}
	if err != nil {
		if ctx.Err() != nil {
			err = errors.Join(ctx.Err(), err)
		} else if errors.Is(err, os.ErrDeadlineExceeded) {
			// The socket timer can fire before the context timer.
			err = errors.Join(context.DeadlineExceeded, err)
		}
	}
	return v, err
}

func (c *Client) get(ctx context.Context) (*conn, error) {
	var stale error
	for {
		select {
		case cn := <-c.idle:
			if cn.alive() {
				return cn, nil
			}
			stale = errors.Join(stale, cn.nc.Close())
		default:
			cn, err := c.dial(ctx)
			if err != nil {
				// A close error on a spent connection only matters beside a failed dial.
				return nil, errors.Join(err, stale)
			}
			return cn, nil
		}
	}
}

// dial opens and authenticates a new connection.
func (c *Client) dial(ctx context.Context) (*conn, error) {
	var nc net.Conn
	var err error
	if c.tls == nil {
		nc, err = c.dialer.DialContext(ctx, "tcp", c.cfg.Addr)
	} else {
		// DialTimeout covers the handshake too.
		nc, err = (&tls.Dialer{NetDialer: &c.dialer, Config: c.tls}).DialContext(ctx, "tcp", c.cfg.Addr)
	}
	if err != nil {
		return nil, transient("dial", err)
	}
	cn := &conn{nc: nc, r: bufio.NewReader(nc), w: bufio.NewWriter(nc)}
	if c.cfg.Password == "" {
		return cn, nil
	}
	auth := []string{"AUTH", c.cfg.Password}
	if c.cfg.Username != "" {
		auth = []string{"AUTH", c.cfg.Username, c.cfg.Password}
	}
	authCtx, cancel := context.WithTimeout(ctx, c.cfg.DialTimeout)
	defer cancel()
	if _, err := roundTrip(authCtx, cn, auth); err != nil {
		closeErr := nc.Close()
		if callErr, ok := errors.AsType[*CallError](err); ok && callErr.Kind == KindRejected {
			return nil, errors.Join(&CallError{Kind: KindRejected, Code: "AUTH"}, closeErr)
		}
		return nil, errors.Join(transient("auth", err), closeErr)
	}
	return cn, nil
}

func (c *Client) keepIdle(cn *conn) bool {
	c.poolMu.Lock()
	defer c.poolMu.Unlock()
	select {
	case <-c.closed:
		return false
	default:
	}
	select {
	case c.idle <- cn:
		return true
	default:
		return false
	}
}

func (c *Client) put(cn *conn) {
	if !cn.discard && c.keepIdle(cn) {
		return
	}
	if err := cn.nc.Close(); err != nil {
		c.closeFailures.Add(1)
	}
}

// CloseFailures counts pooled connections whose Close failed after a successful call.
func (c *Client) CloseFailures() int64 { return c.closeFailures.Load() }

func transient(code string, err error) error {
	if callErr, ok := errors.AsType[*CallError](err); ok {
		return callErr
	}
	return &CallError{Kind: KindTransient, Code: code, cause: err}
}

// Get reads a string key. ok is false when the key is absent.
func (c *Client) Get(ctx context.Context, key string) (value string, ok bool, err error) {
	v, err := c.Do(ctx, "GET", key)
	if err != nil {
		return "", false, err
	}
	if v.Nil {
		return "", false, nil
	}
	if v.Items != nil {
		return "", false, &CallError{Kind: KindRejected, Code: "UNEXPECTED"}
	}
	return v.Str, true, nil
}

// SMembers reads a set's members, in the server's order. An absent key is an empty set.
func (c *Client) SMembers(ctx context.Context, key string) ([]string, error) {
	v, err := c.Do(ctx, "SMEMBERS", key)
	if err != nil {
		return nil, err
	}
	members := make([]string, 0, len(v.Items))
	for _, item := range v.Items {
		if item.Nil || item.Items != nil {
			return nil, &CallError{Kind: KindRejected, Code: "UNEXPECTED"}
		}
		members = append(members, item.Str)
	}
	return members, nil
}

// Itoa formats an integer argument.
func Itoa(n int64) string { return strconv.FormatInt(n, 10) }
