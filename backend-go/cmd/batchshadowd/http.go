package main

import (
	"context"
	"errors"
	"net"
	"net/http"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
)

func healthHandler(stopping <-chan struct{}, ready func(context.Context) error) *http.ServeMux {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /health", func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusOK)
	})
	mux.HandleFunc("GET /ready", func(w http.ResponseWriter, r *http.Request) {
		ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
		defer cancel()
		if ready(ctx) != nil {
			http.Error(w, "shadow unavailable", http.StatusServiceUnavailable)
			return
		}
		select {
		case <-stopping:
			http.Error(w, "shadow unavailable", http.StatusServiceUnavailable)
		default:
			w.WriteHeader(http.StatusOK)
		}
	})
	return mux
}

func serveHTTP(ctx context.Context, addr string, handler http.Handler) error {
	server := &http.Server{
		Handler: handler, ReadHeaderTimeout: 3 * time.Second,
		ReadTimeout: 5 * time.Second, WriteTimeout: 5 * time.Second,
		IdleTimeout: 30 * time.Second, MaxHeaderBytes: 16 << 10,
	}
	var listener net.ListenConfig
	ln, err := listener.Listen(ctx, "tcp", addr)
	if err != nil {
		return errors.New("shadow HTTP bind failed")
	}
	ended := make(chan error, 1)
	go func() { ended <- server.Serve(ln) }()
	select {
	case err := <-ended:
		if !errors.Is(err, http.ErrServerClosed) {
			return errors.New("shadow HTTP listener failed")
		}
	case <-ctx.Done():
		shutdown, cancel := pg.Cleanup(ctx, 8*time.Second)
		defer cancel()
		if server.Shutdown(shutdown) != nil {
			if server.Close() != nil {
				return errors.New("shadow HTTP close failed")
			}
			return errors.New("shadow HTTP shutdown deadline elapsed")
		}
	}
	return nil
}

func readyAfter(started <-chan struct{}, ready func(context.Context) error) func(context.Context) error {
	return func(ctx context.Context) error {
		select {
		case <-started:
			return ready(ctx)
		default:
			return errors.New("shadow workers still starting")
		}
	}
}

func runTasks(ctx context.Context, tasks []func(context.Context) error) error {
	lifetime, cancel := context.WithCancelCause(ctx)
	defer cancel(nil)
	ended := make(chan error, len(tasks))
	for _, task := range tasks {
		go func() { ended <- task(lifetime) }()
	}
	var failed error
	for range tasks {
		if err := <-ended; err != nil {
			failed = errors.Join(failed, err)
			cancel(err)
		}
	}
	return failed
}
