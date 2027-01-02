package main

import (
	"bytes"
	"context"
	"errors"
	"io"
	"net"
	"path"
	"strings"
	"sync"
	"time"

	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/mem"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/encoding/protowire"

	"github.com/BasedHardware/omi/backend-go/internal/apiddiff"
)

// frames passes gRPC messages through as bytes.
type frames struct{}

var errFrame = errors.New("firestore proxy: not a byte frame")

func (frames) Marshal(v any) (mem.BufferSlice, error) {
	b, ok := v.(*[]byte)
	if !ok {
		return nil, errFrame
	}
	return mem.BufferSlice{mem.SliceBuffer(*b)}, nil
}

func (frames) Unmarshal(data mem.BufferSlice, v any) error {
	b, ok := v.(*[]byte)
	if !ok {
		return errFrame
	}
	*b = data.Materialize()
	return nil
}

func (frames) Name() string { return "proto" }

// plan is what the proxy watches for and breaks during one request.
type plan struct {
	atomic []string
	// failFrom is the one-based atomic commit to fail, 0 for none. contention fails that one
	// with ABORTED, which clients retry. Otherwise it and every later one fail for good.
	failFrom   int
	contention bool
	// marker is the document whose first read triggers land, before the reader gets its answer.
	marker string
	land   func(context.Context) error
}

// proxy forwards both servers' Firestore RPCs to the emulator.
type proxy struct {
	upstream *grpc.ClientConn
	server   *grpc.Server
	served   chan error

	mu             sync.Mutex
	plan           plan
	attempts, done int
	landed         bool
	landErr        error
	active         int
	last           time.Time
}

const maxMessage = 64 << 20

func startProxy(ctx context.Context, listen, emulator string) (*proxy, error) {
	upstream, err := grpc.NewClient(emulator, grpc.WithTransportCredentials(insecure.NewCredentials()),
		grpc.WithDefaultCallOptions(grpc.ForceCodecV2(frames{}), grpc.MaxCallRecvMsgSize(maxMessage)))
	if err != nil {
		return nil, err
	}
	listener, err := new(net.ListenConfig).Listen(ctx, "tcp", listen)
	if err != nil {
		return nil, errors.Join(err, upstream.Close())
	}
	p := &proxy{upstream: upstream, served: make(chan error, 1)}
	p.server = grpc.NewServer(grpc.ForceServerCodecV2(frames{}), grpc.MaxRecvMsgSize(maxMessage), grpc.UnknownServiceHandler(p.handle))
	go func() { p.served <- p.server.Serve(listener) }()
	return p, nil
}

func (p *proxy) Close() error {
	p.server.Stop()
	return errors.Join(<-p.served, p.upstream.Close())
}

// arm starts a fresh record under a new plan.
func (p *proxy) arm(next plan) {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.plan, p.attempts, p.done, p.landed, p.landErr = next, 0, 0, false, nil
}

func (p *proxy) record() (commits int, landed bool, err error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.done, p.landed, p.landErr
}

// settle waits until no RPC has run for quiet, so work a server finishes after its response is
// part of the run that caused it. It fails rather than compare a moving state.
func (p *proxy) settle(ctx context.Context, quiet time.Duration) error {
	start := time.Now()
	for {
		p.mu.Lock()
		since := p.last
		if since.Before(start) {
			since = start
		}
		idle := p.active == 0 && time.Since(since) >= quiet
		p.mu.Unlock()
		if idle {
			return nil
		}
		if time.Since(start) > 10*time.Second+quiet {
			return errors.New("firestore traffic did not settle")
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(10 * time.Millisecond):
		}
	}
}

func (p *proxy) handle(_ any, in grpc.ServerStream) error {
	method, _ := grpc.MethodFromServerStream(in)
	md, _ := metadata.FromIncomingContext(in.Context())
	ctx := metadata.NewOutgoingContext(in.Context(), md.Copy())
	name := path.Base(method)
	if name == "Write" {
		return status.Error(codes.Unimplemented, "the parity proxy cannot observe streamed writes")
	}
	out, err := p.upstream.NewStream(ctx, &grpc.StreamDesc{ServerStreams: true, ClientStreams: true}, method)
	if err != nil {
		return err
	}
	if name == "Listen" {
		// A watch stays open, so it does not count as traffic.
		go pump(in, out)
		return replies(in, out, nil)
	}
	p.count(1)
	defer p.count(-1)
	var request []byte
	if err = in.RecvMsg(&request); err != nil {
		return err
	}
	writes, err := atomicWrites(name, request, p.watched())
	if err != nil {
		return err
	}
	if err = p.refuse(writes); err != nil {
		return err
	}
	if err = errors.Join(out.SendMsg(&request), out.CloseSend()); err != nil && !errors.Is(err, io.EOF) {
		return err
	}
	// The first reply proves the read was evaluated. Landing before it is forwarded puts the
	// marker ahead of everything the server does next.
	err = replies(in, out, func() { p.trigger(ctx, request) })
	if err == nil {
		p.mu.Lock()
		p.done += writes
		p.mu.Unlock()
	}
	return err
}

func pump(in grpc.ServerStream, out grpc.ClientStream) {
	for {
		var message []byte
		err := in.RecvMsg(&message)
		if err == nil {
			err = out.SendMsg(&message)
		} else {
			err = errors.Join(err, out.CloseSend())
		}
		if err != nil {
			return
		}
	}
}

// replies forwards the answer. before runs once the read has an answer, which may be "not found"
// or an empty stream, and before the client sees it.
func replies(in grpc.ServerStream, out grpc.ClientStream, before func()) error {
	var message []byte
	err := out.RecvMsg(&message)
	if header, headerErr := out.Header(); headerErr == nil {
		if sendErr := in.SendHeader(header); sendErr != nil {
			return sendErr
		}
	}
	answered := err == nil || errors.Is(err, io.EOF) || status.Code(err) == codes.NotFound
	if answered && before != nil {
		before()
	}
	for err == nil {
		if err = in.SendMsg(&message); err != nil {
			return err
		}
		message = nil
		err = out.RecvMsg(&message)
	}
	in.SetTrailer(out.Trailer())
	if errors.Is(err, io.EOF) {
		return nil
	}
	return err
}

func (p *proxy) count(n int) {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.active += n
	p.last = time.Now()
}

func (p *proxy) watched() []string {
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.plan.atomic
}

func (p *proxy) refuse(writes int) error {
	p.mu.Lock()
	defer p.mu.Unlock()
	if writes == 0 {
		return nil
	}
	p.attempts++
	switch from := p.plan.failFrom; {
	case from == 0 || p.attempts < from:
		return nil
	case !p.plan.contention:
		return status.Error(codes.FailedPrecondition, "parity fault: precondition")
	case p.attempts == from:
		return status.Error(codes.Aborted, "parity fault: contention")
	}
	return nil
}

// trigger stores the marker once, when a request names it.
func (p *proxy) trigger(ctx context.Context, request []byte) {
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.plan.marker == "" || p.landed || p.landErr != nil || !bytes.Contains(request, []byte("/documents/"+p.plan.marker)) {
		return
	}
	// The lock holds back concurrent RPCs until the marker is stored.
	ctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), 5*time.Second)
	defer cancel()
	p.landErr = p.plan.land(ctx)
	p.landed = p.landErr == nil
}

var errWire = status.Error(codes.InvalidArgument, "the parity proxy could not read a Firestore request")

// atomicWrites returns how many independent commits of the watched documents a request makes:
// one for a Commit, one per write for a BatchWrite, which is not atomic.
func atomicWrites(method string, request []byte, watched []string) (int, error) {
	if method != "Commit" && method != "BatchWrite" {
		return 0, nil
	}
	// Commit and BatchWrite both hold their writes in field 2.
	writes, err := messages(request, 2)
	if err != nil {
		return 0, err
	}
	matched := 0
	for _, write := range writes {
		names, err := written(write)
		if err != nil {
			return 0, err
		}
		for _, name := range names {
			if _, doc, _ := strings.Cut(name, "/documents/"); apiddiff.MatchesAny(watched, doc) {
				matched++
				break
			}
		}
	}
	if method == "Commit" {
		return min(matched, 1), nil
	}
	return matched, nil
}

// written names the document of one Write: update (1) and transform (6) hold it in their own
// field 1, delete (2) directly.
func written(write []byte) ([]string, error) {
	var names []string
	for _, field := range []protowire.Number{1, 6} {
		bodies, err := messages(write, field)
		if err != nil {
			return nil, err
		}
		for _, body := range bodies {
			found, err := messages(body, 1)
			if err != nil {
				return nil, err
			}
			for _, name := range found {
				names = append(names, string(name))
			}
		}
	}
	deleted, err := messages(write, 2)
	for _, name := range deleted {
		names = append(names, string(name))
	}
	return names, err
}

// messages returns every length-delimited value of one field.
func messages(data []byte, want protowire.Number) ([][]byte, error) {
	var out [][]byte
	for len(data) > 0 {
		field, kind, n := protowire.ConsumeTag(data)
		if n < 0 {
			return nil, errWire
		}
		data = data[n:]
		size := protowire.ConsumeFieldValue(field, kind, data)
		if size < 0 {
			return nil, errWire
		}
		if field == want && kind == protowire.BytesType {
			value, _ := protowire.ConsumeBytes(data[:size])
			out = append(out, value)
		}
		data = data[size:]
	}
	return out, nil
}
