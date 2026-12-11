package main

import (
	"errors"
	"net/http"
	"testing"
	"testing/synctest"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/silero"
)

type trackingModel struct {
	*silero.Model
	closed chan struct{}
}

func (m *trackingModel) Close() { close(m.closed) }

func TestListenerFailureJoinsSessionBeforeModelClose(t *testing.T) {
	t.Parallel()
	synctest.Test(t, func(t *testing.T) {
		drain := make(chan struct{})
		model := &trackingModel{closed: make(chan struct{})}
		s := &server{drain: drain, model: model}
		if !s.startSession() {
			t.Fatal("session refused before serving failure")
		}
		failure := errors.New("listener failed")
		result := make(chan error, 1)
		go func() {
			result <- s.serve(t.Context(), &http.Server{}, drain, func() error { return failure })
		}()
		synctest.Wait()
		select {
		case <-drain:
		default:
			t.Fatal("listener failure did not trigger drain")
		}
		if s.startSession() {
			t.Fatal("admitted session during drain")
		}
		select {
		case <-model.closed:
			t.Fatal("model closed with an admitted session")
		default:
		}
		s.sessions.Done()
		if err := <-result; !errors.Is(err, failure) {
			t.Fatalf("lost listener failure: %v", err)
		}
		select {
		case <-model.closed:
		default:
			t.Fatal("model still open after shutdown")
		}
	})
}
