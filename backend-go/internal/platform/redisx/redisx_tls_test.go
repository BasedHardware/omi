package redisx_test

import (
	"bufio"
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/pem"
	"errors"
	"io"
	"math/big"
	"net"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/redisx"
)

func TestTLSFromEnvIsOffUnlessTruthy(t *testing.T) {
	t.Parallel()
	for value, want := range map[string]bool{
		"": false, "  ": false, "false": false, "FALSE": false, "0": false, "no": false, " Off ": false,
		"true": true, "TRUE": true, " True ": true, "1": true, "yes": true, "on": true,
	} {
		env := map[string]string{"REDIS_DB_TLS": value, "REDIS_DB_TLS_CA_CERT": " /etc/redis/ca.pem "}
		on, ca, err := redisx.TLSFromEnv(func(k string) string { return env[k] })
		if err != nil || on != want || (on && ca != "/etc/redis/ca.pem") || (!on && ca != "") {
			t.Errorf("REDIS_DB_TLS=%q: on=%v ca=%q err=%v", value, on, ca, err)
		}
	}
	if on, ca, err := redisx.TLSFromEnv(func(string) string { return "" }); on || ca != "" || err != nil {
		t.Errorf("unset: on=%v ca=%q err=%v", on, ca, err)
	}
}

func TestTLSFromEnvRefusesAnUnknownValue(t *testing.T) {
	t.Parallel()
	for _, value := range []string{"tls", "treu", "enable", "2", "y", "required"} {
		env := map[string]string{"REDIS_DB_TLS": value}
		on, ca, err := redisx.TLSFromEnv(func(k string) string { return env[k] })
		if err == nil || on || ca != "" || !strings.Contains(err.Error(), "REDIS_DB_TLS") {
			t.Errorf("REDIS_DB_TLS=%q: on=%v ca=%q err=%v", value, on, ca, err)
		}
	}
}

func TestNewFailsClosedOnAnUnusableCAFile(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	notPEM := filepath.Join(dir, "not.pem")
	if err := os.WriteFile(notPEM, []byte("not a certificate"), 0o600); err != nil {
		t.Fatal(err)
	}
	for name, ca := range map[string]string{
		"missing file": filepath.Join(dir, "missing.pem"), "file without PEM": notPEM,
		"broken inline PEM": "-----BEGIN CERTIFICATE-----\nnot base64\n-----END CERTIFICATE-----\n",
	} {
		if c, err := redisx.New(redisx.Config{Addr: "127.0.0.1:6379", TLS: true, TLSCA: ca}); err == nil || c != nil {
			t.Errorf("%s: client %v, err %v", name, c, err)
		}
	}
	// The CA is only read when TLS is on.
	c, err := redisx.New(redisx.Config{Addr: "127.0.0.1:6379", TLSCA: filepath.Join(dir, "missing.pem")})
	if err != nil {
		t.Fatalf("TLS off: %v", err)
	}
	closeClient(t, c)
}

func TestPlainTCPStaysTheDefault(t *testing.T) {
	t.Parallel()
	stub := startStub(t, nil)
	c, err := redisx.New(redisx.Config{Addr: stub.addr, Password: "pw"})
	if err != nil {
		t.Fatal(err)
	}
	defer closeClient(t, c)
	if v, err := c.Do(t.Context(), "PING"); err != nil || v.Str != "PONG" {
		t.Fatalf("plain PING: %+v, %v", v, err)
	}
	if got := stub.seen(); strings.Join(got, ",") != "AUTH,PING" {
		t.Fatalf("plain commands: %q", got)
	}
}

func TestTLSHandshakeVerifiesTheServer(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	cert, caFile := selfSigned(t, dir, "server")
	_, otherCA := selfSigned(t, dir, "other")
	stub := startStub(t, &tls.Config{Certificates: []tls.Certificate{cert}})

	c, err := redisx.New(redisx.Config{Addr: stub.addr, Username: "default", Password: "pw", TLS: true, TLSCA: caFile})
	if err != nil {
		t.Fatal(err)
	}
	defer closeClient(t, c)
	if v, err := c.Do(t.Context(), "PING"); err != nil || v.Str != "PONG" {
		t.Fatalf("TLS PING: %+v, %v", v, err)
	}
	if got := stub.seen(); strings.Join(got, ",") != "AUTH,PING" {
		t.Fatalf("TLS commands: %q", got)
	}
	if v := stub.version(); v < tls.VersionTLS12 {
		t.Fatalf("negotiated TLS version %x", v)
	}

	// No AUTH or command leaves the client before the certificate checks out.
	for name, cfg := range map[string]redisx.Config{
		"system roots": {Addr: stub.addr, Password: "pw", TLS: true},
		"other CA":     {Addr: stub.addr, Password: "pw", TLS: true, TLSCA: otherCA},
		"other inline": {Addr: stub.addr, Password: "pw", TLS: true, TLSCA: readFile(t, otherCA)},
		"plain client": {Addr: stub.addr, Password: "pw", DialTimeout: 500 * time.Millisecond, CallTimeout: time.Second},
	} {
		c, err := redisx.New(cfg)
		if err != nil {
			t.Fatal(err)
		}
		_, err = c.Do(t.Context(), "PING")
		closeClient(t, c)
		if _, ok := errors.AsType[*redisx.CallError](err); !ok {
			t.Errorf("%s: want a failed call, got %v", name, err)
		}
	}
	if got := stub.seen(); strings.Join(got, ",") != "AUTH,PING" {
		t.Fatalf("untrusted clients reached Redis: %q", got)
	}
}

func TestTLSHandshakeWithAnInlinePEM(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	cert, caFile := selfSigned(t, dir, "server")
	stub := startStub(t, &tls.Config{Certificates: []tls.Certificate{cert}})
	inline := readFile(t, caFile)
	// Literal newlines, and the escaped form a single-line env var carries.
	for name, ca := range map[string]string{"literal": inline, "escaped": strings.ReplaceAll(strings.TrimSpace(inline), "\n", `\n`)} {
		c, err := redisx.New(redisx.Config{Addr: stub.addr, Password: "pw", TLS: true, TLSCA: ca})
		if err != nil {
			t.Fatalf("%s: %v", name, err)
		}
		v, err := c.Do(t.Context(), "PING")
		closeClient(t, c)
		if err != nil || v.Str != "PONG" {
			t.Fatalf("%s inline PEM PING: %+v, %v", name, v, err)
		}
	}
	if got := stub.seen(); strings.Join(got, ",") != "AUTH,PING,AUTH,PING" {
		t.Fatalf("inline PEM commands: %q", got)
	}
	if v := stub.version(); v < tls.VersionTLS12 {
		t.Fatalf("negotiated TLS version %x", v)
	}
}

func TestTLSRejectsPartialOrTruncatedCABundle(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	_, caFile1 := selfSigned(t, dir, "server1")
	_, caFile2 := selfSigned(t, dir, "server2")
	valid1 := readFile(t, caFile1)
	valid2 := readFile(t, caFile2)

	// Positive: two valid certificates in one bundle are accepted.
	both := valid1 + "\n" + valid2
	if c, err := redisx.New(redisx.Config{Addr: "127.0.0.1:6378", TLS: true, TLSCA: both}); err != nil {
		t.Fatalf("valid multi-cert bundle rejected: %v", err)
	} else {
		closeClient(t, c)
	}

	bad := map[string]string{
		"valid_plus_truncated":         valid1 + "\n-----BEGIN CERTIFICATE-----\ntruncated",
		"valid_plus_malformed_plus_ok": valid1 + "\n-----BEGIN CERTIFICATE-----\nnot-base64!!!\n-----END CERTIFICATE-----\n" + valid2,
		"valid_plus_trunc_plus_ok":     valid1 + "\n-----BEGIN CERTIFICATE-----\ntruncated\n" + valid2,
		"malformed_plus_valid":         "-----BEGIN CERTIFICATE-----\nnot-base64!!!\n-----END CERTIFICATE-----\n" + valid1,
		"leading_garbage_plus_valid":   "garbage\n" + valid1,
	}
	for name, body := range bad {
		path := filepath.Join(dir, name+".pem")
		if err := os.WriteFile(path, []byte(body), 0o600); err != nil {
			t.Fatal(err)
		}
		for mode, ca := range map[string]string{"inline": body, "file": path} {
			if _, err := redisx.New(redisx.Config{Addr: "127.0.0.1:6378", TLS: true, TLSCA: ca}); err == nil {
				t.Fatalf("%s (%s): accepted malformed CA bundle", name, mode)
			}
		}
	}
}

func readFile(t *testing.T, path string) string {
	t.Helper()
	b, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}

func TestTLSCAFilePreservesKernelPathSemantics(t *testing.T) {
	t.Parallel()
	root := t.TempDir()
	rootCert, _ := selfSigned(t, root, "ca")
	subDir := filepath.Join(root, "sub")
	targetDir := filepath.Join(subDir, "target")
	if err := os.MkdirAll(targetDir, 0o700); err != nil {
		t.Fatal(err)
	}
	subCert, subCAFile := selfSigned(t, subDir, "ca")
	if err := os.Symlink(targetDir, filepath.Join(root, "link")); err != nil {
		t.Fatal(err)
	}
	for name, badPath := range map[string]string{
		"trailing_slash": root + "/ca.pem/",
		"missing_parent": root + "/missing/../ca.pem",
	} {
		if _, err := redisx.New(redisx.Config{Addr: "127.0.0.1:6378", TLS: true, TLSCA: badPath}); err == nil {
			t.Fatalf("%s (%s): accepted invalid CA path", name, badPath)
		}
	}
	symlinkParentPath := root + "/link/../ca.pem"
	subStub := startStub(t, &tls.Config{MinVersion: tls.VersionTLS12, Certificates: []tls.Certificate{subCert}})
	cSub, err := redisx.New(redisx.Config{Addr: subStub.addr, TLS: true, TLSCA: symlinkParentPath})
	if err != nil {
		t.Fatalf("symlink parent CA load: %v", err)
	}
	defer closeClient(t, cSub)
	if _, err = cSub.Do(t.Context(), "PING"); err != nil {
		t.Fatalf("symlink parent CA did not trust symlink target CA: %v", err)
	}
	rootStub := startStub(t, &tls.Config{MinVersion: tls.VersionTLS12, Certificates: []tls.Certificate{rootCert}})
	cRoot, err := redisx.New(redisx.Config{Addr: rootStub.addr, TLS: true, TLSCA: symlinkParentPath})
	if err != nil {
		t.Fatalf("symlink parent CA load against root stub: %v", err)
	}
	defer closeClient(t, cRoot)
	if _, err = cRoot.Do(t.Context(), "PING"); err == nil {
		t.Fatal("symlink parent CA unexpectedly trusted lexical parent CA")
	}
	k8sDir := filepath.Join(root, "k8s")
	dataDir := filepath.Join(k8sDir, "..2026_12_17")
	if err = os.MkdirAll(dataDir, 0o700); err != nil {
		t.Fatal(err)
	}
	if err = os.WriteFile(filepath.Join(dataDir, "ca.pem"), []byte(readFile(t, subCAFile)), 0o600); err != nil {
		t.Fatal(err)
	}
	if err = os.Symlink("..2026_12_17", filepath.Join(k8sDir, "..data")); err != nil {
		t.Fatal(err)
	}
	if err = os.Symlink("..data/ca.pem", filepath.Join(k8sDir, "ca.pem")); err != nil {
		t.Fatal(err)
	}
	cK8s, err := redisx.New(redisx.Config{Addr: subStub.addr, TLS: true, TLSCA: filepath.Join(k8sDir, "ca.pem")})
	if err != nil {
		t.Fatalf("k8s secret symlink CA load: %v", err)
	}
	defer closeClient(t, cK8s)
	if _, err = cK8s.Do(t.Context(), "PING"); err != nil {
		t.Fatalf("k8s secret symlink CA handshake failed: %v", err)
	}
}

func TestTLSClientRefusesAPlainServer(t *testing.T) {
	t.Parallel()
	_, caFile := selfSigned(t, t.TempDir(), "server")
	stub := startStub(t, nil)
	c, err := redisx.New(redisx.Config{Addr: stub.addr, Password: "pw", TLS: true, TLSCA: caFile,
		DialTimeout: 500 * time.Millisecond, CallTimeout: time.Second})
	if err != nil {
		t.Fatal(err)
	}
	defer closeClient(t, c)
	if _, err := c.Do(t.Context(), "PING"); err == nil {
		t.Fatal("TLS client talked to a plain server")
	}
	if got := stub.seen(); len(got) != 0 {
		t.Fatalf("plain server saw commands: %q", got)
	}
}

// selfSigned writes a self-signed certificate for 127.0.0.1 and returns it with its PEM path.
func selfSigned(t *testing.T, dir, name string) (tls.Certificate, string) {
	t.Helper()
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	tmpl := &x509.Certificate{
		SerialNumber: big.NewInt(time.Now().UnixNano()), Subject: pkix.Name{CommonName: name},
		NotBefore: time.Now().Add(-time.Minute), NotAfter: time.Now().Add(time.Hour),
		IPAddresses: []net.IP{net.IPv4(127, 0, 0, 1)}, IsCA: true, BasicConstraintsValid: true,
		KeyUsage:    x509.KeyUsageDigitalSignature | x509.KeyUsageCertSign,
		ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth},
	}
	der, err := x509.CreateCertificate(rand.Reader, tmpl, tmpl, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(dir, name+".pem")
	if err := os.WriteFile(path, pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}), 0o600); err != nil {
		t.Fatal(err)
	}
	return tls.Certificate{Certificate: [][]byte{der}, PrivateKey: key}, path
}

// stub answers PING with PONG and every other command with OK, over TLS when config is set.
type stub struct {
	addr     string
	mu       sync.Mutex
	commands []string
	tlsVer   uint16
}

func startStub(t *testing.T, config *tls.Config) *stub {
	t.Helper()
	ctx := t.Context()
	rawLn, err := (&net.ListenConfig{}).Listen(ctx, "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	ln := rawLn
	if config != nil {
		ln = tls.NewListener(rawLn, config)
	}
	s := &stub{addr: ln.Addr().String()}
	var wg sync.WaitGroup
	t.Cleanup(func() {
		if closeErr := ln.Close(); closeErr != nil && !errors.Is(closeErr, net.ErrClosed) {
			t.Errorf("close stub listener: %v", closeErr)
		}
		wg.Wait()
	})
	wg.Go(func() {
		for {
			nc, err := ln.Accept()
			if err != nil {
				return
			}
			wg.Go(func() { s.serve(ctx, nc) })
		}
	})
	return s
}

func (s *stub) serve(ctx context.Context, nc net.Conn) {
	defer func() {
		if err := nc.Close(); err != nil && !errors.Is(err, net.ErrClosed) {
			return
		}
	}()
	if err := nc.SetDeadline(time.Now().Add(5 * time.Second)); err != nil {
		return
	}
	if tc, ok := nc.(*tls.Conn); ok {
		if tc.HandshakeContext(ctx) != nil {
			return
		}
		s.mu.Lock()
		s.tlsVer = tc.ConnectionState().Version
		s.mu.Unlock()
	}
	r := bufio.NewReader(nc)
	for {
		args, err := readCommand(r)
		if err != nil {
			return
		}
		s.mu.Lock()
		s.commands = append(s.commands, strings.ToUpper(args[0]))
		s.mu.Unlock()
		reply := "+OK\r\n"
		if strings.EqualFold(args[0], "PING") {
			reply = "+PONG\r\n"
		}
		if _, err := io.WriteString(nc, reply); err != nil {
			return
		}
	}
}

func readCommand(r *bufio.Reader) ([]string, error) {
	line, err := r.ReadString('\n')
	if err != nil || !strings.HasPrefix(line, "*") {
		return nil, errors.Join(err, errors.New("not a command"))
	}
	n, err := strconv.Atoi(strings.TrimSpace(line[1:]))
	if err != nil || n < 1 {
		return nil, errors.New("bad command length")
	}
	args := make([]string, n)
	for i := range args {
		head, err := r.ReadString('\n')
		if err != nil || !strings.HasPrefix(head, "$") {
			return nil, errors.New("bad argument")
		}
		size, err := strconv.Atoi(strings.TrimSpace(head[1:]))
		if err != nil || size < 0 {
			return nil, errors.New("bad argument length")
		}
		buf := make([]byte, size+2)
		if _, err := io.ReadFull(r, buf); err != nil {
			return nil, err
		}
		args[i] = string(buf[:size])
	}
	return args, nil
}

func (s *stub) seen() []string {
	s.mu.Lock()
	defer s.mu.Unlock()
	return append([]string(nil), s.commands...)
}

func (s *stub) version() uint16 {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.tlsVer
}
