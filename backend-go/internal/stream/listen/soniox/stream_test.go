package soniox

import (
	"bytes"
	"errors"
	"strings"
	"testing"
	"time"
)

func replay(t *testing.T) *Stream {
	t.Helper()
	zero := 0
	p := Policy{Mode: "replay_only", Percent: &zero, Language: "multi"}
	s, cfg, err := Open(p, func(at time.Time) bool { return at.Before(time.Unix(100, 0)) }, time.Time{})
	if err != nil || cfg.Binary || strings.Contains(string(cfg.Data), "language_hints") || strings.Contains(string(cfg.Data), "api_key") {
		t.Fatalf("invalid auto config: %v", err)
	}
	return s
}

func TestSonioxWire(t *testing.T) {
	s := replay(t)
	now := time.Time{}
	for i, tc := range []struct{ in, want []byte }{
		{nil, nil}, {[]byte{1}, nil}, {[]byte{2, 3}, []byte{1, 2}}, {[]byte{4, 5, 6}, []byte{3, 4, 5, 6}},
	} {
		f, err := s.Audio(now, tc.in)
		if err != nil || f.Binary != (tc.want != nil) || !bytes.Equal(f.Data, tc.want) {
			t.Fatalf("audio %d", i)
		}
	}
	if f, err := s.Keepalive(now.Add(9 * time.Second)); err != nil || f.Data != nil {
		t.Fatal("early keepalive")
	}
	now = now.Add(10 * time.Second)
	if f, err := s.Keepalive(now); err != nil || f.Binary || string(f.Data) != `{"type": "keepalive"}` {
		t.Fatal("missing keepalive")
	}
	if _, err := s.Finalize(now); err != nil {
		t.Fatal(err)
	}
	if _, err := s.Finalize(now); !errors.Is(err, ErrProtocol) {
		t.Fatal("overlapping checkpoint")
	}
	out, err := s.Receive(now, []byte(`{"tokens":[{"text":"<fin>"},{"text":"<end>","is_final":true}]}`))
	if err != nil || out.Checkpoint {
		t.Fatal("false ack")
	}
	out, err = s.Receive(now, []byte(`{"tokens":[{"text":"<fin>","is_final":true}]}`))
	if err != nil || !out.Checkpoint {
		t.Fatal("missing ack")
	}
	if _, err = s.Receive(now, []byte(`{"tokens":[{"text":"word","is_final":true,"start_ms":1,"end_ms":15}]}`)); err != nil {
		t.Fatal(err)
	}
	f, tail, err := s.Finish(now)
	if err != nil || f.Binary || f.Data == nil || len(f.Data) != 0 || len(tail.Batches) != 1 {
		t.Fatal("missing terminal flush")
	}
	if _, err = s.Audio(now, []byte{1, 2}); !errors.Is(err, ErrProtocol) {
		t.Fatal("audio after end")
	}
	out, err = s.Receive(now, []byte(`{"finished":true}`))
	if err != nil || !out.Finished || len(out.Batches) != 0 {
		t.Fatal("duplicate flush")
	}
	if _, err = s.EOF(now); !errors.Is(err, ErrProtocol) {
		t.Fatal("double close")
	}
}

func TestSonioxZeroAndRevocation(t *testing.T) {
	now := time.Time{}
	if _, _, err := Open(Policy{}, nil, now); !errors.Is(err, ErrPolicy) {
		t.Fatal("implicit policy")
	}
	s := replay(t)
	if _, err := s.Audio(now, []byte{1}); err != nil {
		t.Fatal(err)
	}
	if f, _, err := s.Finish(now); err != nil || f.Data != nil {
		t.Fatal("empty stream sent marker")
	}
	s = replay(t)
	if _, err := s.Audio(now, make([]byte, 32001)); !errors.Is(err, ErrProtocol) {
		t.Fatal("oversize input")
	}
	if _, err := s.Receive(now, []byte(`{"tokens":[{"text":"pending","is_final":true,"start_ms":2,"end_ms":5}]}`)); err != nil {
		t.Fatal(err)
	}
	if out, err := s.EOF(time.Unix(100, 0)); !errors.Is(err, ErrPolicy) || len(out.Batches) != 0 {
		t.Fatal("leaked after revocation")
	}
}

func TestSonioxWords(t *testing.T) {
	s := replay(t)
	now := time.Time{}
	for _, raw := range []string{
		`{"tokens":[{"text":"re","language":"en","speaker":"2","is_final":true,"start_ms":0,"end_ms":100},{"text":"place"}],"total_audio_proc_ms":5000}`,
		`{"tokens":[{"text":"play","language":"fr","speaker":2,"is_final":true,"start_ms":200,"end_ms":300},{"text":" ignore","translation_status":"translation"}],"total_audio_proc_ms":1299}`,
	} {
		if out, err := s.Receive(now, []byte(raw)); err != nil || len(out.Batches) != 0 {
			t.Fatal("premature word")
		}
	}
	out, err := s.Receive(now, []byte(`{"total_audio_proc_ms":1300}`))
	if err != nil || len(out.Batches) != 1 {
		t.Fatal("missing settled word")
	}
	seg := out.Batches[0][0]
	if seg.Text != "replay" || seg.Language != "" || seg.Speaker != "SPEAKER_01" || len(seg.Ranges) != 2 || seg.Ranges[1][0] != .2 {
		t.Fatalf("lost evidence: %+v", seg)
	}
	out, err = s.Receive(now, []byte(`{"tokens":[
		{"text":"skip","is_final":true},{"text":" first","is_final":true,"start_ms":10,"end_ms":50},
		{"text":"next","is_final":true,"start_ms":3050,"end_ms":3200},
		{"text":"last ","speaker":"4","is_final":true,"start_ms":3200,"end_ms":3000}]}`))
	if err != nil || len(out.Batches) != 1 || len(out.Batches[0]) != 3 {
		t.Fatal("boundary")
	}
	last := out.Batches[0][2]
	if !last.Abstain || len(last.Ranges) != 0 || last.End != last.Start || last.Text != "last" {
		t.Fatal("invalid evidence")
	}
}

func TestSonioxRefusalAndEOF(t *testing.T) {
	for _, tc := range []struct {
		raw  string
		want error
	}{
		{`{"error_code":402,"error_message":"never reflect"}`, ErrProvider},
		{`{"tokens":[{"is_final":true,"is_final":false}]}`, ErrProtocol},
		{"null", ErrProtocol},
		{strings.Repeat(" ", (256<<10)+1), ErrProtocol},
		{"", nil},
	} {
		s := replay(t)
		now := time.Time{}
		if _, err := s.Receive(now, []byte(`{"tokens":[{"text":"kept","is_final":true,"start_ms":0,"end_ms":1},{"text":"maybe"}]}`)); err != nil {
			t.Fatal(err)
		}
		var out Result
		var err error
		if tc.raw == "" {
			out, err = s.EOF(now)
		} else {
			out, err = s.Receive(now, []byte(tc.raw))
		}
		if !errors.Is(err, tc.want) || out.Finished || out.Checkpoint || len(out.Batches) != 1 || out.Batches[0][0].Text != "kept" {
			t.Fatal("terminal result")
		}
		if _, err = s.Receive(now, []byte("{}")); !errors.Is(err, ErrProtocol) {
			t.Fatal("accepted after refusal")
		}
	}
}

func TestSonioxBoundedEvidence(t *testing.T) {
	for _, n := range []int{256, 257, 4096} {
		s := replay(t)
		piece := `{"text":"é","is_final":true,"start_ms":5,"end_ms":10}`
		raw := `{"tokens":[` + strings.Repeat(piece+",", min(n, 257)-1) + piece + `],"finished":true}`
		if n == 4096 {
			raw = strings.Replace(`{"tokens":[`+piece+","+piece+`],"finished":true}`, "é", strings.Repeat("é", n), 1)
		}
		out, err := s.Receive(time.Time{}, []byte(raw))
		if err != nil || len(out.Batches) == 0 {
			t.Fatal("evidence")
		}
		first := out.Batches[0][0]
		if first.Abstain != (n == 257) || n == 257 && len(first.Ranges) != 0 || n == 4096 && len(out.Batches) != 2 {
			t.Fatal("bounds")
		}
	}
}
