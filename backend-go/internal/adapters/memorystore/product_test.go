package memorystore

import (
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func TestListAllowance(t *testing.T) {
	now := &clock.Fixed{T: time.Unix(1, 0)}
	s := NewProduct(History{Clock: now}, crypt.Codec{}, "2", "")
	for range 2 {
		if !s.take() {
			t.Fatal("initial token missing")
		}
	}
	if s.take() {
		t.Fatal("initial allowance")
	}
	now.T = now.T.Add(time.Second)
	if s.take() {
		t.Fatal("in-flight limit exceeded")
	}
	s.release()
	if !s.take() {
		t.Fatal("refilled token unavailable")
	}
	s.release()
	s.release()
	now.T = now.T.Add(999 * time.Millisecond)
	if s.take() {
		t.Fatal("early refill")
	}
	now.T = now.T.Add(time.Millisecond)
	if !s.take() || s.take() {
		t.Fatal("expected one token")
	}
	s.release()
}
