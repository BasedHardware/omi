package docstoretest

import (
	"bytes"
	"context"
	"errors"
	"io"
	"net"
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

type authorize func(method string, request []byte) error

func forward(upstream *grpc.ClientConn, check authorize) grpc.StreamHandler {
	return func(_ any, client grpc.ServerStream) error {
		method, _ := grpc.MethodFromServerStream(client)
		var request []byte
		if err := client.RecvMsg(&request); err != nil {
			return err
		}
		if err := check(method, request); err != nil {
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
	config := b.config
	config.Emulator = RefusingEndpoint(tb, config.Emulator, code, paths...)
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

// RefusingEndpoint proxies the emulator except for requests matching the specified paths.
func RefusingEndpoint(tb testing.TB, host string, code codes.Code, paths ...string) string {
	tb.Helper()
	return proxyEndpoint(tb, host, func(_ string, request []byte) error {
		for _, path := range paths {
			if bytes.Contains(request, []byte(path)) {
				return status.Error(code, "fixture refusal")
			}
		}
		return nil
	})
}

func proxyEndpoint(tb testing.TB, host string, check authorize) string {
	tb.Helper()
	upstream, err := grpc.NewClient(host, grpc.WithTransportCredentials(insecure.NewCredentials()),
		grpc.WithDefaultCallOptions(grpc.ForceCodec(frame{})))
	if err != nil {
		tb.Fatal(err)
	}
	server := grpc.NewServer(grpc.ForceServerCodec(frame{}), grpc.UnknownServiceHandler(forward(upstream, check)))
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
	return listener.Addr().String()
}
