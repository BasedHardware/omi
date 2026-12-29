package pushd

import (
	"strconv"
	"testing"
)

func TestRecordCloseCapacityAndRetirement(t *testing.T) {
	t.Parallel()
	for _, phase := range []ClosePhase{CloseCommit, CloseAbort} {
		s := NewCloseState()
		p := Process{RequestID: "one", Phase: phase, SourceTailDurable: true, Watermark: 4}
		for i := range 128 {
			p.ConversationID = strconv.Itoa(i)
			if !s.Audio(p.ConversationID, 4) {
				t.Fatal(i)
			}
			if status, base := s.Prepare(p, nil); status != "prepared" || base != 4 {
				t.Fatal(i, status, base)
			}
			s.Accept(p)
		}
		p.ConversationID = "128"
		if status, _ := s.Prepare(p, nil); status != "capacity" {
			t.Fatal(status)
		}
		for i := range 128 {
			s.Retire(strconv.Itoa(i))
		}
		if s.Audio("0", 1) {
			t.Fatal("audio after terminal")
		}
		if status, _ := s.Prepare(p, nil); status != "prepared" {
			t.Fatal(status)
		}
		s.Audio("128", 4)
		s.Accept(p)
		s.Retire("128")
		p.ConversationID = "127"
		if status := s.Validate(p); status != "accepted" && status != "aborted" {
			t.Fatal(status)
		}
		p.ConversationID = "0"
		if status := s.Validate(p); status != "unknown" {
			t.Fatal(status)
		}
		if !s.Audio("0", 2) {
			t.Fatal("evicted")
		}
		if status, base := s.Prepare(p, nil); status != "prepared" || base != 2 {
			t.Fatal(status, base)
		}
	}
}
