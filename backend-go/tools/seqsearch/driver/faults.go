//go:build seqsearch

package main

import (
	"bytes"
	"context"
	"io"
	"net"
	"regexp"
	"strings"
	"sync"
	"time"

	"cloud.google.com/go/firestore/apiv1/firestorepb"
	"github.com/jackc/pgx/v5/pgproto3"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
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
	conns  []net.Conn

	database string
	busy     chan struct{} // held by the open document transaction
	open     [][]byte      // document transactions that began here
	calls    sync.WaitGroup
	upstream *grpc.ClientConn // the emulator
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
func plugIn(f *faults, postgres string, firestore *grpc.ClientConn) (pg, fs string, stop func()) {
	sql := must(net.Listen("tcp", "127.0.0.1:0"))
	docs := must(net.Listen("tcp", "127.0.0.1:0"))
	go f.servePG(sql, postgres)
	f.upstream = firestore
	server := f.serveFirestore(docs)
	return sql.Addr().String(), docs.Addr().String(), func() { sql.Close(); server.Stop() }
}

func (f *faults) isDead() bool {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.dead
}

// What becomes of a commit.
const pass, refuse, loseReply = 0, 1, 2

// commit decides about one commit on one side ("pg" or "fs").
func (f *faults) commit(side string) int {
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
	for _, c := range f.conns {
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
		f.conns = append(f.conns, client)
		f.mu.Unlock()
		go (&pgConn{f: f, client: client, server: server, status: 'I', sql: map[string]string{}}).run()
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
	in, out := pgproto3.NewBackend(c.client, c.client), pgproto3.NewFrontend(c.server, c.server)
	hello, err := in.ReceiveStartupMessage()
	if err != nil {
		return
	}
	out.Send(hello)
	go c.answers(out, in)
	for out.Flush() == nil {
		message, err := in.Receive()
		if err != nil {
			return
		}
		if c.commits(message) {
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
		out.Send(message)
	}
}

// commits reports whether this message makes writes durable: COMMIT, or a writing statement
// outside a transaction.
func (c *pgConn) commits(message pgproto3.FrontendMessage) bool {
	c.mu.Lock()
	defer c.mu.Unlock()
	switch m := message.(type) {
	case *pgproto3.Query:
		return strings.EqualFold(strings.Trim(m.String, " \n;"), "commit") || c.status == 'I' && writes.MatchString(m.String)
	case *pgproto3.Parse:
		c.sql[m.Name] = m.Query
	case *pgproto3.Bind:
		return c.status == 'I' && writes.MatchString(c.sql[m.PreparedStatement])
	}
	return false
}

func (c *pgConn) answers(out *pgproto3.Frontend, in *pgproto3.Backend) {
	defer c.client.Close()
	for {
		message, err := out.Receive()
		if err != nil {
			return
		}
		ready, done := message.(*pgproto3.ReadyForQuery)
		c.mu.Lock()
		if done {
			c.status = ready.TxStatus
		}
		lost := c.lost
		c.mu.Unlock()
		if lost && done {
			c.f.cut()
			return
		}
		if in.Send(message); !lost && in.Flush() != nil {
			return
		}
	}
}

// rawCodec passes gRPC messages through unread.
type rawCodec struct{}

func (rawCodec) Name() string                  { return "proto" }
func (rawCodec) Marshal(v any) ([]byte, error) { return *v.(*[]byte), nil }
func (rawCodec) Unmarshal(data []byte, v any) error {
	*v.(*[]byte) = bytes.Clone(data)
	return nil
}

// turn lets one document transaction run at a time. Two at once can block each other in
// the emulator until its own timeout, in real time that no virtual clock can shorten.
func (f *faults) turn(method string, request []byte) {
	var read firestorepb.BatchGetDocumentsRequest
	if !strings.HasSuffix(method, "/BeginTransaction") &&
		(!strings.HasSuffix(method, "/BatchGetDocuments") || proto.Unmarshal(request, &read) != nil || read.GetNewTransaction() == nil) {
		return
	}
	select {
	case f.busy <- struct{}{}:
	case <-time.After(2 * time.Second): // one inside another
	}
}

// ended frees the turn after a commit or rollback.
func (f *faults) ended(method string) {
	if strings.HasSuffix(method, "/Commit") || strings.HasSuffix(method, "/Rollback") {
		select {
		case <-f.busy:
		default:
		}
	}
}

// began remembers a transaction that this answer opens.
func (f *faults) began(method string, answer []byte) {
	var opened interface {
		proto.Message
		GetTransaction() []byte
	} = &firestorepb.BatchGetDocumentsResponse{}
	if strings.HasSuffix(method, "/BeginTransaction") {
		opened = &firestorepb.BeginTransactionResponse{}
	} else if !strings.HasSuffix(method, "/BatchGetDocuments") {
		return
	}
	if proto.Unmarshal(answer, opened) == nil && len(opened.GetTransaction()) > 0 {
		f.mu.Lock()
		f.open = append(f.open, opened.GetTransaction())
		f.mu.Unlock()
	}
}

// rollback ends the open transactions, as the service does some time after a client is
// gone. Until then they hold locks, in real time that no virtual clock can shorten.
// One that is already over refuses, which is fine.
func (f *faults) rollback() {
	f.calls.Wait()
	f.mu.Lock()
	ids := f.open
	f.open = nil
	f.mu.Unlock()
	ctx := metadata.AppendToOutgoingContext(context.Background(), "authorization", "Bearer owner")
	for _, id := range ids {
		firestorepb.NewFirestoreClient(f.upstream).Rollback(ctx, &firestorepb.RollbackRequest{Database: f.database, Transaction: id})
	}
}

// serveFirestore relays calls that send one message, which is all the worker makes.
func (f *faults) serveFirestore(l net.Listener) *grpc.Server {
	relay := func(_ any, in grpc.ServerStream) error {
		f.calls.Add(1)
		defer f.calls.Done()
		method, _ := grpc.MethodFromServerStream(in)
		md, _ := metadata.FromIncomingContext(in.Context())
		var msg []byte
		if err := in.RecvMsg(&msg); err != nil {
			return err
		}
		decision, lost := pass, status.Error(codes.DeadlineExceeded, "write lost")
		var request firestorepb.CommitRequest
		if f.isDead() {
			return status.Error(codes.Canceled, "worker is dead") // no client retries this
		} else if strings.HasSuffix(method, "/Commit") && proto.Unmarshal(msg, &request) == nil && len(request.GetWrites()) > 0 {
			decision = f.commit("fs")
		}
		if decision != pass {
			defer f.cut()
		}
		f.turn(method, msg)
		defer f.ended(method)
		if decision == refuse {
			return lost
		}
		// Read an answer to its end even if the client is gone: it may open a transaction.
		ctx, cancel := context.WithTimeout(metadata.NewOutgoingContext(context.WithoutCancel(in.Context()), md), time.Minute)
		defer cancel()
		out, err := f.upstream.NewStream(ctx, &grpc.StreamDesc{ServerStreams: true}, method, grpc.ForceCodec(rawCodec{}))
		if err != nil || out.SendMsg(&msg) != nil || out.CloseSend() != nil {
			return lost
		}
		for {
			var answer []byte
			if err := out.RecvMsg(&answer); err == io.EOF && decision == pass {
				return nil
			} else if decision == loseReply {
				return lost
			} else if err != nil {
				return err
			}
			f.began(method, answer)
			if err := in.SendMsg(&answer); err != nil && in.Context().Err() == nil {
				return err
			}
		}
	}
	proxy := grpc.NewServer(grpc.ForceServerCodec(rawCodec{}), grpc.UnknownServiceHandler(relay))
	go proxy.Serve(l)
	return proxy
}
