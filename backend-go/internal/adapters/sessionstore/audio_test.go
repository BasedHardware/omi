package sessionstore

import (
	"errors"
	"testing"
	"time"
)

func TestNoAudioIsHandedOutWithoutALeaveOutList(t *testing.T) {
	s := &Store{} // No database: an empty list is refused before anything is read.
	if got, err := s.ClaimAudio(t.Context(), time.Now(), 4, AudioLeaveOut{}); !errors.Is(err, errNoLeaveOut) || got != nil {
		t.Fatal(got, err)
	}
}
