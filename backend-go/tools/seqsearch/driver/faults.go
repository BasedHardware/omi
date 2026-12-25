//go:build seqsearch

package main

import (
	"bufio"
	"bytes"
	"context"
	"encoding/binary"
	"io"
	"net"
	"regexp"
	"strings"
	"sync"

	"cloud.google.com/go/firestore/apiv1/firestorepb"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/proto"
)

// faults sits between one worker and its two databases. It counts commits and can stop one
// before it lands, or land it and lose the answer. A kill also cuts everything afterwards,
// for good: the next worker gets new faults, so nothing of a dead one can still write.
type faults struct {
	mu     sync.Mutex
	armed  string // "pg-before" and so on, or empty
	left   int
	kill   bool
	fired  bool
	dead   bool
	onKill func()
	conns  map[net.Conn]struct{}
}

func (f *faults) arm(what string, n int, kill bool) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.armed, f.left, f.kill = what, max(n, 1), kill
}

// outcome reports whether a fault fired since the last call and whether the worker died.
func (f *faults) outcome() (fired, died bool) {
	f.mu.Lock()
	defer f.mu.Unlock()
	fired, f.fired = f.fired, false
	return fired, f.dead
}

// plugIn opens both proxies and returns their addresses and what closes them.
func plugIn(f *faults, postgres, firestore string) (pg, fs string, stop func()) {
	sql := must(net.Listen("tcp", "127.0.0.1:0"))
	docs := must(net.Listen("tcp", "127.0.0.1:0"))
	go f.servePG(sql, postgres)
	server := must(f.serveFirestore(docs, firestore))
	return sql.Addr().String(), docs.Addr().String(), func() { sql.Close(); server.Stop() }
}

func (f *faults) isDead() bool {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.dead
}

type verdict int

const (
	pass verdict = iota
	refuse
	loseReply
)

// commit decides about one commit on one side ("pg" or "fs").
func (f *faults) commit(side string) verdict {
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.dead {
		return refuse
	}
	when, ok := strings.CutPrefix(f.armed, side+"-")
	if !ok {
		return pass
	}
	if f.left--; f.left > 0 {
		return pass
	}
	f.armed, f.fired, f.dead = "", true, f.kill
	if when == "before" {
		return refuse
	}
	return loseReply
}

// cut drops every connection if the worker is dead.
func (f *faults) cut() {
	f.mu.Lock()
	defer f.mu.Unlock()
	if !f.dead {
		return
	}
	for c := range f.conns {
		c.Close()
	}
	f.onKill()
}

func (f *faults) servePG(l net.Listener, upstream string) {
	for {
		client, err := l.Accept()
		if err != nil {
			return
		}
		server, err := net.Dial("tcp", upstream)
		if err != nil || f.isDead() {
			client.Close()
			continue
		}
		f.mu.Lock()
		f.conns[client] = struct{}{}
		f.mu.Unlock()
		go func() {
			(&pgConn{f: f, client: client, server: server, status: 'I', sql: map[string]string{}}).run()
			f.mu.Lock()
			delete(f.conns, client)
			f.mu.Unlock()
		}()
	}
}

// pgConn relays the PostgreSQL wire protocol and knows where commits are.
type pgConn struct {
	f              *faults
	client, server net.Conn
	mu             sync.Mutex
	status         byte // of the last ReadyForQuery: I outside a transaction
	lost           bool // swallow the next answer, then hang up
	sql            map[string]string
}

var writes = regexp.MustCompile(`(?i)\b(INSERT|UPDATE|DELETE)\b`)

func (c *pgConn) run() {
	defer c.client.Close()
	defer c.server.Close()
	in := bufio.NewReader(c.client)
	size := make([]byte, 4) // the startup message has no type byte
	if _, err := io.ReadFull(in, size); err != nil {
		return
	}
	c.server.Write(size)
	if _, err := io.CopyN(c.server, in, int64(binary.BigEndian.Uint32(size))-4); err != nil {
		return
	}
	go c.answers()
	for {
		kind, body, err := readPG(in)
		if err != nil {
			return
		}
		if c.commits(kind, body) {
			switch c.f.commit("pg") {
			case refuse:
				c.f.cut()
				return
			case loseReply:
				c.mu.Lock()
				c.lost = true
				c.mu.Unlock()
			}
		}
		if _, err = c.server.Write(framePG(kind, body)); err != nil {
			return
		}
	}
}

// commits reports whether this message makes writes durable: COMMIT, or a writing statement
// outside a transaction.
func (c *pgConn) commits(kind byte, body []byte) bool {
	c.mu.Lock()
	defer c.mu.Unlock()
	switch kind {
	case 'Q':
		text := strings.TrimSpace(strings.TrimRight(string(body), "\x00;"))
		return strings.EqualFold(text, "commit") || c.status == 'I' && writes.MatchString(text)
	case 'P':
		if parts := bytes.SplitN(body, []byte{0}, 3); len(parts) == 3 {
			c.sql[string(parts[0])] = string(parts[1])
		}
	case 'B':
		parts := bytes.SplitN(body, []byte{0}, 3)
		return len(parts) == 3 && c.status == 'I' && writes.MatchString(c.sql[string(parts[1])])
	}
	return false
}

func (c *pgConn) answers() {
	defer c.client.Close()
	out := bufio.NewReader(c.server)
	for {
		kind, body, err := readPG(out)
		if err != nil {
			return
		}
		c.mu.Lock()
		if kind == 'Z' {
			c.status = body[0]
		}
		lost := c.lost
		c.mu.Unlock()
		if lost {
			if kind == 'Z' {
				c.f.cut()
				return
			}
			continue
		}
		if _, err := c.client.Write(framePG(kind, body)); err != nil {
			return
		}
	}
}

func readPG(r io.Reader) (byte, []byte, error) {
	head := make([]byte, 5)
	if _, err := io.ReadFull(r, head); err != nil {
		return 0, nil, err
	}
	body := make([]byte, int(binary.BigEndian.Uint32(head[1:]))-4)
	_, err := io.ReadFull(r, body)
	return head[0], body, err
}

func framePG(kind byte, body []byte) []byte {
	return append(binary.BigEndian.AppendUint32([]byte{kind}, uint32(len(body)+4)), body...)
}

// rawCodec passes gRPC messages through unread.
type rawCodec struct{}

func (rawCodec) Name() string                  { return "proto" }
func (rawCodec) Marshal(v any) ([]byte, error) { return *v.(*[]byte), nil }
func (rawCodec) Unmarshal(data []byte, v any) error {
	*v.(*[]byte) = bytes.Clone(data)
	return nil
}

func (f *faults) serveFirestore(l net.Listener, upstream string) (*grpc.Server, error) {
	server, err := grpc.NewClient(upstream, grpc.WithTransportCredentials(insecure.NewCredentials()))
	if err != nil {
		return nil, err
	}
	relay := func(_ any, in grpc.ServerStream) error {
		if f.isDead() {
			return status.Error(codes.Canceled, "worker is dead")
		}
		method, _ := grpc.MethodFromServerStream(in)
		md, _ := metadata.FromIncomingContext(in.Context())
		ctx, cancel := context.WithCancel(metadata.NewOutgoingContext(in.Context(), md))
		defer cancel()
		out, err := server.NewStream(ctx, &grpc.StreamDesc{ClientStreams: true, ServerStreams: true}, method, grpc.ForceCodec(rawCodec{}))
		if err != nil {
			return err
		}
		go func() {
			for {
				var msg []byte
				if in.RecvMsg(&msg) != nil {
					out.CloseSend()
					return
				}
				if err := out.SendMsg(&msg); err != nil {
					return
				}
			}
		}()
		for {
			var msg []byte
			if err := out.RecvMsg(&msg); err == io.EOF {
				return nil
			} else if err != nil {
				return err
			}
			if err := in.SendMsg(&msg); err != nil {
				return err
			}
		}
	}
	commit := func(srv any, in grpc.ServerStream) error {
		method, _ := grpc.MethodFromServerStream(in)
		if !strings.HasSuffix(method, "/Commit") {
			return relay(srv, in)
		}
		var msg []byte
		if err := in.RecvMsg(&msg); err != nil {
			return err
		}
		decision := pass
		var request firestorepb.CommitRequest
		if f.isDead() {
			decision = refuse
		} else if proto.Unmarshal(msg, &request) == nil && len(request.GetWrites()) > 0 {
			decision = f.commit("fs")
		}
		lost := status.Error(codes.DeadlineExceeded, "write lost")
		if decision == refuse {
			f.cut()
			return lost
		}
		md, _ := metadata.FromIncomingContext(in.Context())
		var reply []byte
		err := server.Invoke(metadata.NewOutgoingContext(context.WithoutCancel(in.Context()), md), method, &msg, &reply, grpc.ForceCodec(rawCodec{}))
		if decision == loseReply {
			f.cut()
			return lost
		}
		if err != nil {
			return err
		}
		return in.SendMsg(&reply)
	}
	proxy := grpc.NewServer(grpc.ForceServerCodec(rawCodec{}), grpc.UnknownServiceHandler(commit))
	go func() {
		proxy.Serve(l)
		server.Close()
	}()
	return proxy, nil
}
