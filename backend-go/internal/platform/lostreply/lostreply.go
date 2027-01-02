// Package lostreply lets a test carry out a call to a store and lose the reply. One plain TCP
// proxy serves Redis, Firestore and Postgres, because all three send keys and field names as
// readable bytes.
package lostreply

import (
	"bytes"
	"io"
	"net"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

// settle is how long a store gets to apply a call before its connection is cut. Firestore and
// Postgres may answer in pieces, so the first bytes back do not prove that the call was applied.
const settle = 250 * time.Millisecond

// Proxy forwards to addr and returns its own address. The first request that carries match
// reaches the store; its reply is dropped and the connection closed. lost counts such requests.
func Proxy(tb testing.TB, addr, match string) (proxyAddr string, lost func() int) {
	tb.Helper()
	return ProxyTimes(tb, addr, match, 1)
}

// ProxyTimes is Proxy for the first times matching requests.
func ProxyTimes(tb testing.TB, addr, match string, times int) (proxyAddr string, lost func() int) {
	tb.Helper()
	p := &proxy{addr: addr, match: []byte(match), times: times}
	return p.listen(tb), func() int { return int(p.lost.Load()) }
}

// Forward runs prepare on every new upstream connection before relaying bytes in
// either direction. Unlike Proxy, it forwards all replies.
func Forward(tb testing.TB, addr string, prepare func(net.Conn) error) string {
	tb.Helper()
	p := &proxy{addr: addr, prepare: prepare}
	return p.listen(tb)
}

func (p *proxy) listen(tb testing.TB) string {
	tb.Helper()
	var config net.ListenConfig
	listener, err := config.Listen(tb.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		tb.Fatal(err)
	}
	p.conns = map[net.Conn]struct{}{}
	p.group.Go(func() { p.accept(tb, listener) })
	tb.Cleanup(func() {
		if err := listener.Close(); err != nil {
			tb.Error(err)
		}
		p.closeAll()
		p.group.Wait()
	})
	return listener.Addr().String()
}

type proxy struct {
	prepare func(net.Conn) error
	addr    string
	match   []byte
	times   int
	lost    atomic.Int32
	group   sync.WaitGroup
	mu      sync.Mutex
	done    bool
	conns   map[net.Conn]struct{}
}

func (p *proxy) accept(tb testing.TB, listener net.Listener) {
	tb.Helper()
	var dialer net.Dialer
	for {
		client, err := listener.Accept()
		if err != nil {
			return
		}
		server, err := dialer.DialContext(tb.Context(), "tcp", p.addr)
		if err != nil {
			drop(client)
			continue
		}
		if !p.track(client, server) {
			return
		}
		if p.prepare != nil {
			if err := p.prepare(server); err != nil {
				tb.Errorf("prepare upstream connection: %v", err)
				drop(client, server)
				continue
			}
			p.group.Go(func() { relay(client, server) })
			p.group.Go(func() { relay(server, client) })
			continue
		}
		var cut atomic.Bool
		p.group.Go(func() { p.requests(client, server, &cut) })
		p.group.Go(func() { p.replies(client, server, &cut) })
	}
}

func relay(dst, src net.Conn) {
	// Either side can disconnect, including when the test closes the proxy.
	defer drop(dst, src)
	if _, err := io.Copy(dst, src); err != nil {
		return
	}
}

func (p *proxy) track(conns ...net.Conn) bool {
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.done {
		drop(conns...)
		return false
	}
	for _, conn := range conns {
		p.conns[conn] = struct{}{}
	}
	return true
}

func (p *proxy) closeAll() {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.done = true
	for conn := range p.conns {
		drop(conn)
	}
}

func (p *proxy) requests(client, server net.Conn, cut *atomic.Bool) {
	defer drop(client, server)
	buffer := make([]byte, 64<<10)
	var seen []byte // The end of earlier reads, so a split match is still found.
	for {
		n, err := client.Read(buffer)
		if n > 0 {
			seen = append(seen, buffer[:n]...)
			hit := bytes.Contains(seen, p.match) && p.lose()
			if hit {
				cut.Store(true)
			}
			seen = bytes.Clone(seen[max(0, len(seen)-len(p.match)+1):])
			if _, writeErr := server.Write(buffer[:n]); writeErr != nil {
				return
			}
			if hit {
				time.Sleep(settle)
				return
			}
		}
		if err != nil {
			return
		}
	}
}

// lose reports whether the reply to this matching request is to be lost.
func (p *proxy) lose() bool {
	p.mu.Lock()
	defer p.mu.Unlock()
	if int(p.lost.Load()) >= p.times {
		return false
	}
	p.lost.Add(1)
	return true
}

func (p *proxy) replies(client, server net.Conn, cut *atomic.Bool) {
	defer drop(client, server)
	buffer := make([]byte, 64<<10)
	for {
		n, err := server.Read(buffer)
		if cut.Load() {
			// Drain without forwarding until requests closes the connection.
			if _, copyErr := io.Copy(io.Discard, server); copyErr != nil {
				return
			}
			return
		}
		if n > 0 {
			if _, writeErr := client.Write(buffer[:n]); writeErr != nil {
				return
			}
		}
		if err != nil {
			return
		}
	}
}

// drop closes connections that the peer may already have closed.
func drop(conns ...net.Conn) {
	for _, conn := range conns {
		if conn.Close() != nil {
			continue
		}
	}
}
