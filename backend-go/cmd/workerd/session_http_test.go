package main

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/binary"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/batch"
	"github.com/BasedHardware/omi/backend-go/internal/batch/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSessionOwnerProofBindsMethodAndPath(t *testing.T) {
	secret := []byte("synthetic-edge-key-at-least-32-bytes")
	s := sessionHTTP{secret: secret, clock: clock.Fixed{T: time.Unix(100, 0)}}
	path := sessionStatusPath + "bp_go_example"
	proof := func(method, path, subject string) string {
		mac := hmac.New(sha256.New, secret)
		mac.Write([]byte(method + "\n" + path + "\n" + subject))
		return subject + "." + base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
	}
	subject := base64.RawURLEncoding.EncodeToString([]byte("owner"))
	request := httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil)
	request.Header.Set("X-Omi-Session-Owner", proof(http.MethodGet, path, subject+":125"))
	if got := s.owner(request).uid; got != "owner" {
		t.Fatal(got)
	}
	request.URL.Path += "-different"
	if got := s.owner(request).uid; got != "" {
		t.Fatal("proof reused on a different handle")
	}
	request.URL.Path = path
	request.Header.Set("X-Omi-Session-Owner", proof(http.MethodGet, path, subject+":99"))
	if got := s.owner(request).uid; got != "" {
		t.Fatal("expired proof accepted")
	}
	for _, tc := range []struct {
		claim  string
		status int
	}{
		{":125:byok", http.StatusForbidden},
		{":125", http.StatusUnauthorized},
		{":125:platform", http.StatusNoContent},
	} {
		request := httptest.NewRequestWithContext(t.Context(), http.MethodPost, sessionAdmissionPath, nil)
		request.Header.Set("X-Omi-Session-Owner", proof(http.MethodPost, request.URL.Path, subject+tc.claim))
		response := httptest.NewRecorder()
		s.auth(func(w http.ResponseWriter, _ *http.Request, _ string) {
			w.WriteHeader(http.StatusNoContent)
		})(response, request)
		if response.Code != tc.status {
			t.Errorf("%q admission status = %d, want %d", tc.claim, response.Code, tc.status)
		}
	}
}

func TestSessionVADRecordsQuietPCMAndKeepsSpeech(t *testing.T) {
	var wav bytes.Buffer
	wav.WriteString("RIFF")
	put := func(n uint32) { wav.Write(binary.LittleEndian.AppendUint32(nil, n)) }
	put(36 + 4)
	wav.WriteString("WAVEfmt ")
	put(16)
	put(0x00010001)
	put(16000)
	put(32000)
	put(0x00100002)
	wav.WriteString("data")
	put(4)
	put(0)
	duration, quiet, err := inspectSessionWAV(wav.Bytes())
	if duration != 2.0/16000 || !quiet || err != nil {
		t.Fatalf("quiet PCM: %v %v %v", duration, quiet, err)
	}
	wav.Bytes()[wav.Len()-1] = 0xff
	if _, quiet, err := inspectSessionWAV(wav.Bytes()); quiet || err != nil {
		t.Fatalf("speech PCM: %v %v", quiet, err)
	}
	if _, _, err := inspectSessionWAV(wav.Bytes()[:wav.Len()-1]); err == nil {
		t.Fatal("truncated audio accepted")
	}
}

func TestSessionSettlesPositiveVADWithoutRecoverableWords(t *testing.T) {
	raw := []byte(`{"audio_seconds":2,"speech_seconds":1.5,"words":[]}`)
	receipt := batch.ResultReceipt{Outcome: rules.NoRecoverableSpeech, SpeechSeconds: new(1.5)}
	result, err := speechResult(raw, 2, &receipt)
	if err != nil || !result.Failed || result.SpeechSeconds != 0 || len(result.Payload) != 0 {
		t.Fatalf("empty recognition settlement: %+v, %v", result, err)
	}
	receipt.Outcome = rules.Silence
	if _, err := speechResult(raw, 2, &receipt); !errors.Is(err, session.ErrInvalid) {
		t.Fatalf("positive VAD accepted as silence: %v", err)
	}
	receipt.Outcome = rules.NoRecoverableSpeech
	*receipt.SpeechSeconds = 1
	if _, err := speechResult(raw, 2, &receipt); !errors.Is(err, session.ErrInvalid) {
		t.Fatalf("mismatched worker speech accepted: %v", err)
	}
}
