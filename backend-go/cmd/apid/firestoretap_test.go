package main

import (
	"errors"
	"io"
	"maps"
	"net"
	"path"
	"strings"
	"sync"
	"testing"

	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/mem"
	"google.golang.org/grpc/metadata"
	"google.golang.org/protobuf/encoding/protowire"
)

// frames passes gRPC messages through as bytes.
type frames struct{}

var errNotFrame = errors.New("firestore tap: not a byte frame")

func (frames) Marshal(v any) (mem.BufferSlice, error) {
	b, ok := v.(*[]byte)
	if !ok {
		return nil, errNotFrame
	}
	return mem.BufferSlice{mem.SliceBuffer(*b)}, nil
}

func (frames) Unmarshal(data mem.BufferSlice, v any) error {
	b, ok := v.(*[]byte)
	if !ok {
		return errNotFrame
	}
	*b = data.Materialize()
	return nil
}

func (frames) Name() string { return "proto" }

// firestoreTap is a loopback gRPC proxy in front of the Firestore emulator. Every RPC a client
// pointed at it makes is forwarded unchanged and counted: a document get as one read of its
// collection, any other method by name. It sees all of a process's Firestore traffic, not
// just one call site's.
type firestoreTap struct {
	mu   sync.Mutex
	open bool
	rpcs map[string]int
	held map[string]func()
}

// hold runs fn before the next call of method is forwarded, once.
func (tap *firestoreTap) hold(method string, fn func()) {
	tap.mu.Lock()
	defer tap.mu.Unlock()
	tap.held = map[string]func(){method: fn}
}

func (tap *firestoreTap) release(method string) {
	tap.mu.Lock()
	fn := tap.held[path.Base(method)]
	delete(tap.held, path.Base(method))
	tap.mu.Unlock()
	if fn != nil {
		fn()
	}
}

func newFirestoreTap(t *testing.T, emulator string) (*firestoreTap, string) {
	t.Helper()
	upstream, err := grpc.NewClient(emulator, grpc.WithTransportCredentials(insecure.NewCredentials()))
	if err != nil {
		t.Fatal(err)
	}
	tap := &firestoreTap{}
	server := grpc.NewServer(grpc.ForceServerCodecV2(frames{}), grpc.UnknownServiceHandler(func(_ any, in grpc.ServerStream) error {
		method, _ := grpc.MethodFromServerStream(in)
		md, _ := metadata.FromIncomingContext(in.Context())
		out, dialErr := upstream.NewStream(metadata.NewOutgoingContext(in.Context(), md.Copy()),
			&grpc.StreamDesc{ServerStreams: true, ClientStreams: true}, method, grpc.ForceCodecV2(frames{}))
		if dialErr != nil {
			return dialErr
		}
		go func() {
			for {
				var msg []byte
				if in.RecvMsg(&msg) != nil {
					// The client finished sending (or left); a failed half-close ends the stream anyway.
					if out.CloseSend() == nil {
						return
					}
					return
				}
				tap.record(method, msg)
				tap.release(method)
				if out.SendMsg(&msg) != nil {
					return
				}
			}
		}()
		for first := true; ; first = false {
			var msg []byte
			recvErr := out.RecvMsg(&msg)
			if first {
				if header, e := out.Header(); e == nil {
					if e = in.SendHeader(header); e != nil {
						return e
					}
				}
			}
			if recvErr != nil {
				in.SetTrailer(out.Trailer())
				if errors.Is(recvErr, io.EOF) {
					return nil
				}
				return recvErr
			}
			if path.Base(method) == "RunQuery" {
				tap.countPayload("query documents", msg, 1)
			}
			if sendErr := in.SendMsg(&msg); sendErr != nil {
				return sendErr
			}
		}
	}))
	ln, err := new(net.ListenConfig).Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	served := make(chan error, 1)
	go func() { served <- server.Serve(ln) }()
	t.Cleanup(func() {
		server.Stop()
		if err := errors.Join(<-served, upstream.Close()); err != nil {
			t.Error(err)
		}
	})
	return tap, ln.Addr().String()
}

// Count RunQueryResponse.document and CommitRequest.writes on the wire.
// A read-only transaction may send Commit with an empty writes array.
func (tap *firestoreTap) countPayload(label string, msg []byte, target protowire.Number) {
	tap.mu.Lock()
	defer tap.mu.Unlock()
	for tap.open && len(msg) > 0 {
		field, _, n := protowire.ConsumeField(msg)
		if n < 0 {
			tap.rpcs["unparsed"]++
			return
		}
		if field == target {
			tap.rpcs[label]++
		}
		msg = msg[n:]
	}
}

func (tap *firestoreTap) record(method string, msg []byte) {
	if path.Base(method) == "Commit" {
		tap.countPayload("writes", msg, 2)
	}
	tap.mu.Lock()
	defer tap.mu.Unlock()
	if !tap.open {
		return
	}
	if path.Base(method) != "BatchGetDocuments" {
		tap.rpcs[path.Base(method)]++
		return
	}
	// BatchGetDocumentsRequest field 2 is the repeated document name.
	for len(msg) > 0 {
		field, kind, n := protowire.ConsumeTag(msg)
		if n < 0 {
			tap.rpcs["unparsed"]++
			return
		}
		msg = msg[n:]
		if field == 2 && kind == protowire.BytesType {
			name, m := protowire.ConsumeBytes(msg)
			if m < 0 {
				tap.rpcs["unparsed"]++
				return
			}
			_, doc, _ := strings.Cut(string(name), "/documents/")
			tap.rpcs[path.Dir(doc)]++
			msg = msg[m:]
			continue
		}
		m := protowire.ConsumeFieldValue(field, kind, msg)
		if m < 0 {
			tap.rpcs["unparsed"]++
			return
		}
		msg = msg[m:]
	}
}

func (tap *firestoreTap) start() {
	tap.mu.Lock()
	defer tap.mu.Unlock()
	tap.rpcs, tap.open = map[string]int{}, true
}

func (tap *firestoreTap) stop() map[string]int {
	tap.mu.Lock()
	defer tap.mu.Unlock()
	tap.open = false
	return maps.Clone(tap.rpcs)
}
