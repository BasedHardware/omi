package docstoretest

import (
	"bytes"
	"context"
	"errors"
	"io"
	"net"
	"strings"
	"testing"

	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/status"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// frame passes one gRPC message through the proxy as bytes.
type frame struct{}

func (frame) Name() string { return "proto" }

func (frame) Marshal(value any) ([]byte, error) {
	data, ok := value.(*[]byte)
	if !ok {
		return nil, errors.New("not a frame")
	}
	return *data, nil
}

func (frame) Unmarshal(data []byte, value any) error {
	target, ok := value.(*[]byte)
	if !ok {
		return errors.New("not a frame")
	}
	*target = bytes.Clone(data)
	return nil
}

// faults is what a proxy does to a call: refuse it, or end its answer before a reply.
type faults struct {
	refuse func(request []byte) error
	ends   func(method string, reply []byte) bool
}

// forward relays one call to upstream, with these faults.
func forward(upstream *grpc.ClientConn, f faults) grpc.StreamHandler {
	return func(_ any, client grpc.ServerStream) error {
		method, _ := grpc.MethodFromServerStream(client)
		var request []byte
		if err := client.RecvMsg(&request); err != nil {
			return err
		}
		if err := f.refuse(request); err != nil {
			return err
		}
		call, err := upstream.NewStream(client.Context(), &grpc.StreamDesc{ServerStreams: true}, method)
		if err != nil {
			return err
		}
		err = errors.Join(call.SendMsg(&request), call.CloseSend())
		for err == nil {
			var reply []byte
			if err = call.RecvMsg(&reply); err == nil {
				if f.ends(method, reply) {
					return nil
				}
				err = client.SendMsg(&reply)
			}
		}
		if errors.Is(err, io.EOF) {
			return nil
		}
		return err
	}
}

// Refusing opens another store on the same database. It answers code to every request that names any of paths.
func (b Bench) Refusing(tb testing.TB, code codes.Code, paths ...string) *docstore.Store {
	tb.Helper()
	return b.faulty(tb, faults{
		refuse: func(request []byte) error {
			for _, path := range paths {
				if bytes.Contains(request, []byte(path)) {
					return status.Error(code, "fixture refusal")
				}
			}
			return nil
		},
		ends: func(string, []byte) bool { return false },
	})
}

// EndingEarly opens another store on the same database. A query ends without an error before the document at path.
func (b Bench) EndingEarly(tb testing.TB, path string) *docstore.Store {
	tb.Helper()
	return b.faulty(tb, faults{
		refuse: func([]byte) error { return nil },
		ends: func(method string, reply []byte) bool {
			return strings.HasSuffix(method, "/RunQuery") && bytes.Contains(reply, []byte(path))
		},
	})
}

func (b Bench) faulty(tb testing.TB, f faults) *docstore.Store {
	tb.Helper()
	upstream, err := grpc.NewClient(b.config.Emulator, grpc.WithTransportCredentials(insecure.NewCredentials()),
		grpc.WithDefaultCallOptions(grpc.ForceCodec(frame{})))
	if err != nil {
		tb.Fatal(err)
	}
	server := grpc.NewServer(grpc.ForceServerCodec(frame{}), grpc.UnknownServiceHandler(forward(upstream, f)))
	listener, err := (&net.ListenConfig{}).Listen(context.Background(), "tcp", "127.0.0.1:0")
	if err != nil {
		tb.Fatal(err)
	}
	done := make(chan error, 1)
	go func() { done <- server.Serve(listener) }()
	tb.Cleanup(func() {
		server.Stop()
		if stopErr := errors.Join(<-done, upstream.Close()); stopErr != nil && !errors.Is(stopErr, grpc.ErrServerStopped) {
			tb.Error(stopErr)
		}
	})
	tb.Setenv(HostEnv, "") // Otherwise the client dials the emulator past the proxy.
	config := b.config
	config.Emulator = listener.Addr().String()
	docs, err := docstore.Open(context.Background(), config)
	if err != nil {
		tb.Fatal(err)
	}
	tb.Cleanup(func() {
		if closeErr := docs.Close(); closeErr != nil {
			tb.Error(closeErr)
		}
	})
	return docs
}
