package main

import (
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"errors"
	"io"
	"math/big"
	"net"
	"slices"
	"sync"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgproto3"
)

// loginProxy stands where Cloud SQL's IAM login does: TLS only, a cleartext password checked
// against the tokens the test still counts as unexpired, then the session relayed to a
// connection the proxy opened to the test's Postgres with the test's own credentials.
type loginProxy struct {
	upstream string // the admin database URL
	tls      *tls.Config
	mu       sync.Mutex
	valid    map[string]bool
	logins   []string // the password of every login attempt, in order
	refused  int
	ended    int
}

func newLoginProxy(t *testing.T, upstream string) (*loginProxy, string) {
	t.Helper()
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	template := &x509.Certificate{SerialNumber: big.NewInt(1), Subject: pkix.Name{CommonName: "login-proxy"},
		NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(time.Hour), IPAddresses: []net.IP{net.IPv4(127, 0, 0, 1)}}
	der, err := x509.CreateCertificate(rand.Reader, template, template, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	p := &loginProxy{upstream: upstream, valid: map[string]bool{},
		tls: &tls.Config{MinVersion: tls.VersionTLS12, Certificates: []tls.Certificate{{Certificate: [][]byte{der}, PrivateKey: key}}}}
	ln, err := new(net.ListenConfig).Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	var sessions sync.WaitGroup
	go func() {
		for {
			conn, acceptErr := ln.Accept()
			if acceptErr != nil {
				return
			}
			sessions.Go(func() {
				// Closed connections end every session with an error; only the logins matter.
				if err := p.session(conn); err != nil {
					p.mu.Lock()
					p.ended++
					p.mu.Unlock()
				}
			})
		}
	}()
	t.Cleanup(func() {
		if err := ln.Close(); err != nil {
			t.Error(err)
		}
		sessions.Wait()
	})
	return p, ln.Addr().String()
}

func (p *loginProxy) accept(tokens ...string) {
	p.mu.Lock()
	defer p.mu.Unlock()
	for _, token := range tokens {
		p.valid[token] = true
	}
}

// expire refuses every token seen so far, as an hour later Cloud SQL would.
func (p *loginProxy) expire() {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.valid = map[string]bool{}
}

func (p *loginProxy) attempts() ([]string, int) {
	p.mu.Lock()
	defer p.mu.Unlock()
	return slices.Clone(p.logins), p.refused
}

func (p *loginProxy) check(password string) bool {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.logins = append(p.logins, password)
	if !p.valid[password] {
		p.refused++
	}
	return p.valid[password]
}

func (p *loginProxy) session(raw net.Conn) error {
	client, startup, err := p.login(raw)
	if err != nil || startup == nil {
		return errors.Join(err, raw.Close())
	}
	// Log in upstream as the test's own admin (the CI server checks passwords; a local one
	// may trust loopback), keeping the client's session settings, then hand the session over.
	cfg, err := pgconn.ParseConfig(p.upstream)
	if err != nil {
		return errors.Join(err, client.Close())
	}
	for name, value := range startup.Parameters {
		if name != "user" && name != "database" {
			cfg.RuntimeParams[name] = value
		}
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	conn, err := pgconn.ConnectConfig(ctx, cfg)
	if err != nil {
		return errors.Join(err, client.Close())
	}
	up, err := conn.Hijack()
	if err != nil {
		return errors.Join(err, client.Close(), conn.Close(ctx))
	}
	front := pgproto3.NewBackend(client, client)
	front.Send(&pgproto3.AuthenticationOk{})
	for name, value := range up.ParameterStatuses {
		front.Send(&pgproto3.ParameterStatus{Name: name, Value: value})
	}
	front.Send(&pgproto3.BackendKeyData{ProcessID: up.PID, SecretKey: up.SecretKey})
	front.Send(&pgproto3.ReadyForQuery{TxStatus: up.TxStatus})
	if err = front.Flush(); err != nil {
		return errors.Join(err, client.Close(), up.Conn.Close())
	}
	return relay(client, up.Conn)
}

// login runs TLS and the password exchange. A refused login returns no startup message.
func (p *loginProxy) login(raw net.Conn) (net.Conn, *pgproto3.StartupMessage, error) {
	first, err := pgproto3.NewBackend(raw, raw).ReceiveStartupMessage()
	if err != nil {
		return nil, nil, err
	}
	if _, ssl := first.(*pgproto3.SSLRequest); !ssl {
		return nil, nil, errors.New("plaintext login refused")
	}
	if _, err = raw.Write([]byte("S")); err != nil {
		return nil, nil, err
	}
	client := tls.Server(raw, p.tls)
	front := pgproto3.NewBackend(client, client)
	msg, err := front.ReceiveStartupMessage()
	startup, ok := msg.(*pgproto3.StartupMessage)
	if err != nil || !ok {
		return nil, nil, errors.Join(err, errors.New("no startup message"))
	}
	front.Send(&pgproto3.AuthenticationCleartextPassword{})
	if err = errors.Join(front.Flush(), front.SetAuthType(pgproto3.AuthTypeCleartextPassword)); err != nil {
		return nil, nil, err
	}
	reply, err := front.Receive()
	password, ok := reply.(*pgproto3.PasswordMessage)
	if err != nil || !ok {
		return nil, nil, errors.Join(err, errors.New("no password"))
	}
	if p.check(password.Password) {
		return client, startup, nil
	}
	front.Send(&pgproto3.ErrorResponse{Severity: "FATAL", Code: "28P01", Message: `password authentication failed for user "` + startup.Parameters["user"] + `"`})
	return nil, nil, front.Flush()
}

// relay copies both ways until either side closes, then closes both.
func relay(a, b net.Conn) error {
	done := make(chan error, 1)
	go func() {
		_, err := io.Copy(b, a)
		done <- errors.Join(err, b.Close())
	}()
	_, err := io.Copy(a, b)
	return errors.Join(err, a.Close(), <-done)
}
