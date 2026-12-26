// Package soniox replays a single Soniox provider epoch. It owns no network,
// credentials, admission, audio custody or persistence authority.
package soniox

import (
	"encoding/json"
	"errors"
	"time"
)

// Policy is an optional section of the pinned listend snapshot. It cannot
// authorize paid calls. No policy, including one with a missing zero, is
// interpreted as permission to start a live session.
type Policy struct {
	Mode     string `json:"mode"`
	Percent  *int   `json:"percent"`
	Language string `json:"language"`
}

// Valid restricts replay to profiles whose language hints we can reproduce.
func (p Policy) Valid() bool {
	return p.Mode == "replay_only" && p.Percent != nil && *p.Percent == 0 &&
		(p.Language == "en" || p.Language == "multi")
}

var (
	// ErrPolicy reports a disabled, expired or replaced replay policy.
	ErrPolicy = errors.New("soniox: replay unavailable")
	// ErrProtocol rejects invalid input without reflecting frame data.
	ErrProtocol = errors.New("soniox: invalid stream transition or frame")
	// ErrProvider reports a terminal provider error.
	ErrProvider = errors.New("soniox: provider refused stream")
)

// Frame represents a provider WebSocket message. A nil Data slice means no send,
// unlike the empty text frame that signals the end of audio.
type Frame struct {
	Binary bool
	Data   []byte
}

// Stream is driven in wire order by one caller. An emitted frame is not
// evidence of a successful send, client receipt or archive commit.
type Stream struct {
	current                              func(time.Time) bool
	lastWrite                            time.Time
	hasAudio, finalizing, ending, closed bool
	odd                                  []byte
	words                                assembler
}

// Open builds a credential-free config for differential replay. Deliberately
// no API key, context, custom vocabulary, endpoint or dialer.
func Open(p Policy, current func(time.Time) bool, now time.Time) (*Stream, Frame, error) {
	if !p.Valid() || current == nil || !current(now) {
		return nil, Frame{}, ErrPolicy
	}
	config := map[string]any{
		"model": "stt-rt-v6", "audio_format": "pcm_s16le", "sample_rate": 16000,
		"num_channels": 1, "enable_speaker_diarization": true, "enable_language_identification": true,
	}
	if p.Language == "en" {
		config["language_hints"] = []string{"en"}
	}
	data, err := json.Marshal(config)
	if err != nil {
		return nil, Frame{}, ErrProtocol
	}
	return &Stream{current: current, lastWrite: now}, Frame{Data: data}, nil
}

func (s *Stream) check(now time.Time) error {
	if s.closed {
		return ErrProtocol
	}
	if s.current == nil || !s.current(now) {
		s.closed = true
		s.words = assembler{}
		s.odd = nil
		return ErrPolicy
	}
	return nil
}

// Audio carries the last odd byte into the next write, as SafeSonioxSocket
// does. A partial sample never appears on the wire or counts as audio.
func (s *Stream) Audio(now time.Time, pcm []byte) (Frame, error) {
	if err := s.check(now); err != nil {
		return Frame{}, err
	}
	if s.ending || len(pcm) > 32000 {
		return Frame{}, ErrProtocol
	}
	if len(pcm) == 0 {
		return Frame{}, nil
	}
	data := make([]byte, len(s.odd)+len(pcm))
	copy(data, s.odd)
	copy(data[len(s.odd):], pcm)
	s.odd = nil
	if n := len(data); n%2 != 0 {
		s.odd = []byte{data[n-1]}
		data = data[:n-1]
	}
	if len(data) == 0 {
		return Frame{}, nil
	}
	s.hasAudio = true
	s.lastWrite = now
	return Frame{Binary: true, Data: data}, nil
}

// Keepalive follows the Python writer's ten-second idle cadence.
func (s *Stream) Keepalive(now time.Time) (Frame, error) {
	if err := s.check(now); err != nil {
		return Frame{}, err
	}
	if s.ending || now.Sub(s.lastWrite) < 10*time.Second {
		return Frame{}, nil
	}
	s.lastWrite = now
	return Frame{Data: []byte(`{"type": "keepalive"}`)}, nil
}

// Finalize requests one checkpoint. Only a final <fin> can acknowledge it.
func (s *Stream) Finalize(now time.Time) (Frame, error) {
	if err := s.check(now); err != nil {
		return Frame{}, err
	}
	if !s.hasAudio || s.ending || s.finalizing {
		return Frame{}, ErrProtocol
	}
	s.lastWrite, s.finalizing = now, true
	return Frame{Data: []byte(`{"type": "finalize"}`)}, nil
}

// Finish sends the empty text marker only for a stream that sent audio.
// Responses, including remaining final words, may arrive during drain.
func (s *Stream) Finish(now time.Time) (Frame, Result, error) {
	if err := s.check(now); err != nil {
		return Frame{}, Result{}, err
	}
	if s.ending {
		return Frame{}, Result{}, ErrProtocol
	}
	s.ending = true
	s.odd = nil
	tail := Result{Batches: s.words.tail(nil)}
	if !s.hasAudio {
		s.closed = true
		return Frame{}, tail, nil
	}
	return Frame{Data: []byte{}}, tail, nil
}

// Result separates finalized callback batches from control acknowledgements.
type Result struct {
	Batches    [][]Segment
	Checkpoint bool
	Finished   bool
}

// Receive consumes one response. A terminal error may still carry the last
// previously finalized word, as in SafeSonioxSocket._recv_loop's finally.
func (s *Stream) Receive(now time.Time, data []byte) (Result, error) {
	if err := s.check(now); err != nil {
		return Result{}, err
	}
	msg, err := parse(data)
	if err != nil {
		return s.end(), err
	}
	var out Result
	out.Batches = s.words.apply(msg)
	if s.finalizing {
		for _, t := range msg.Tokens {
			if t.Final && t.Text == "<fin>" {
				s.finalizing = false
				out.Checkpoint = true
				break
			}
		}
	}
	if msg.Finished {
		tail := s.end()
		out.Batches = append(out.Batches, tail.Batches...)
		out.Finished = true
	}
	return out, nil
}

// EOF releases a committed suffix once. Transport closure is not a provider
// finish or a successful checkpoint.
func (s *Stream) EOF(now time.Time) (Result, error) {
	if err := s.check(now); err != nil {
		return Result{}, err
	}
	return s.end(), nil
}

func (s *Stream) end() Result {
	s.closed = true
	s.odd = nil
	return Result{Batches: s.words.tail(nil)}
}
