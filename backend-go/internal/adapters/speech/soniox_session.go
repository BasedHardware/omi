package speech

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"mime/multipart"
	"net/http"
	"strconv"
	"strings"
	"time"
	"unicode"

	"github.com/google/uuid"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/pg"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

const sonioxOrigin = "https://api.soniox.com/v1"

// ReservedSoniox submits and polls Soniox work backed by a compute reservation.
type ReservedSoniox struct {
	// observe429 counts each reserved HTTP rejection before any retry.
	observe429 func()
	origin     string
	key        string
	http       *http.Client
	clock      clock.Clock
	logger     *slog.Logger
}

// NewReservedSoniox constructs a Soniox client for reserved calls.
func NewReservedSoniox(key string, clk clock.Clock, logger *slog.Logger, observe429 func()) *ReservedSoniox {
	return &ReservedSoniox{origin: sonioxOrigin, key: key, clock: clk, logger: logger, observe429: observe429, http: &http.Client{
		Timeout:       20 * time.Second,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}}
}

type sonioxState struct {
	ID     string `json:"id"`
	Status string `json:"status"`
}

type sonioxReply struct {
	Text   *string       `json:"text"`
	Tokens []sonioxToken `json:"tokens"`
}

type sonioxToken struct {
	Text       string          `json:"text"`
	Start      *float64        `json:"start_ms"`
	End        *float64        `json:"end_ms"`
	Speaker    json.RawMessage `json:"speaker"`
	Language   string          `json:"language"`
	Final      *bool           `json:"is_final"`
	Translated string          `json:"translation_status"`
}

// SendReserved reuses Python's async Soniox file/transcription protocol. The
// paid create is issued once, after the caller consumed the SQL grant.
func (s *ReservedSoniox) SendReserved(ctx context.Context, a queue.Admitting, in Request) (Transcript, error) {
	if err := ctx.Err(); err != nil {
		return Transcript{}, unbilledSendError{err}
	}
	if err := a.Err(); err != nil {
		return Transcript{}, unbilledSendError{err}
	}
	if !validKey(s.key) || in.UseOwnerKey || len(in.Audio) == 0 || len(in.Audio) > maxAudioBytes {
		return Transcript{}, unbilledSendError{failure(CauseInput)}
	}
	call, cancel := context.WithTimeout(ctx, 120*time.Second)
	defer cancel()
	var framing bytes.Buffer
	form := multipart.NewWriter(&framing)
	if _, err := form.CreateFormFile("file", "capture.wav"); err != nil {
		return Transcript{}, unbilledSendError{failure(CauseInput)}
	}
	prefix := framing.Len()
	if err := form.Close(); err != nil {
		return Transcript{}, unbilledSendError{failure(CauseInput)}
	}
	body := io.MultiReader(bytes.NewReader(framing.Bytes()[:prefix]), bytes.NewReader(in.Audio),
		bytes.NewReader(framing.Bytes()[prefix:]))
	var file, transcription sonioxState
	if err := s.call(call, http.MethodPost, "/files", form.FormDataContentType(), body, &file); err != nil {
		return Transcript{}, unbilledSendError{err}
	}
	fileID, err := uuid.Parse(file.ID)
	if err != nil {
		return Transcript{}, unbilledSendError{failure(CauseInvalidReply)}
	}
	filePath := "/files/" + fileID.String()
	var path string
	release := func() {
		if path != "" {
			s.remove(ctx, path)
		}
		s.remove(ctx, filePath)
	}
	handedOff := false
	defer func() {
		if !handedOff {
			release()
		}
	}()
	payload, err := json.Marshal(map[string]any{
		"model": "stt-async-v6", "file_id": fileID.String(), "enable_speaker_diarization": !in.DisableDiarization,
		"enable_language_identification": true,
	})
	if err != nil {
		return Transcript{}, unbilledSendError{failure(CauseInput)}
	}
	// No transport retry around this paid POST, even if its reply is lost.
	// Only an explicit unbilled 429 rate-limit refusal may retry within the call budget.
	sendErr := s.createTranscription(call, payload, &transcription)
	if sendErr != nil {
		return Transcript{}, sendErr
	}
	id, err := uuid.Parse(transcription.ID)
	if err != nil {
		return Transcript{}, failure(CauseInvalidReply)
	}
	path = "/transcriptions/" + id.String()
	out, err := s.readTranscript(call, path, transcription, in.Language)
	if err != nil {
		return Transcript{}, err
	}
	out.Release = release
	handedOff = true
	return out, nil
}

type rateLimitedError struct{ error }

func (e rateLimitedError) Unwrap() error { return e.error }

func isRateLimited(err error) bool {
	var rl rateLimitedError
	return errors.As(err, &rl)
}

func (s *ReservedSoniox) createTranscription(call context.Context, payload []byte, dst *sonioxState) error {
	delay := time.Second
	for {
		err := s.call(call, http.MethodPost, "/transcriptions", "application/json", bytes.NewReader(payload), dst)
		if err == nil || !isRateLimited(err) || ReservedSendMayBePaid(err) {
			return err
		}
		select {
		case <-call.Done():
			return unbilledSendError{call.Err()}
		case <-s.clock.After(delay):
			delay = min(2*delay, 4*time.Second)
		}
	}
}

func (s *ReservedSoniox) readTranscript(call context.Context, path string, transcription sonioxState, language string) (Transcript, error) {
	delay := 500 * time.Millisecond
	for transcription.Status != "completed" {
		if transcription.Status != "queued" && transcription.Status != "processing" {
			return Transcript{}, failure(CauseInvalidReply)
		}
		select {
		case <-call.Done():
			return Transcript{}, call.Err()
		case <-s.clock.After(delay):
			delay = min(2*delay, 2*time.Second)
		}
		if err := s.call(call, http.MethodGet, path, "", nil, &transcription); err != nil {
			if isRateLimited(err) {
				continue
			}
			return Transcript{}, err
		}
	}
	var result sonioxReply
	for {
		err := s.call(call, http.MethodGet, path+"/transcript", "", nil, &result)
		if err == nil {
			return sonioxTranscript(result, language)
		}
		if !isRateLimited(err) {
			return Transcript{}, err
		}
		select {
		case <-call.Done():
			return Transcript{}, call.Err()
		case <-s.clock.After(delay):
			delay = min(2*delay, 2*time.Second)
		}
	}
}

func (s *ReservedSoniox) call(ctx context.Context, method, path, contentType string, body io.Reader, dst any) error {
	req, err := http.NewRequestWithContext(ctx, method, s.origin+path, body)
	if err != nil {
		return failure(CauseInput)
	}
	req.Header.Set("Authorization", "Bearer "+s.key)
	if contentType != "" {
		req.Header.Set("Content-Type", contentType)
	}
	resp, err := s.http.Do(req)
	if err != nil {
		return unresolvedSend(ctx)
	}
	if resp.StatusCode == http.StatusTooManyRequests && s.observe429 != nil {
		s.observe429()
	}
	raw, oversized, readErr := readReply(resp)
	if oversized || readErr != nil {
		return unresolvedSend(ctx)
	}
	if method == http.MethodDelete && resp.StatusCode == http.StatusNotFound {
		return nil
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		cause := rejection(resp.StatusCode, raw, false)
		err := failure(cause)
		if cause == CauseProviderRateLimit {
			err = rateLimitedError{err}
		}
		if path == "/transcriptions" && method == http.MethodPost &&
			(resp.StatusCode == http.StatusPaymentRequired || resp.StatusCode == http.StatusTooManyRequests) {
			err = unbilledSendError{err}
		}
		return err
	}
	if dst != nil && json.Unmarshal(raw, dst) != nil {
		return failure(CauseInvalidReply)
	}
	return nil
}

func (s *ReservedSoniox) remove(ctx context.Context, path string) {
	cleanup, cancel := pg.Cleanup(ctx, 5*time.Second)
	defer cancel()
	if err := s.call(cleanup, http.MethodDelete, path, "", nil, nil); err != nil && s.logger != nil {
		s.logger.Warn("could not remove Soniox staging data")
	}
}

func sonioxTranscript(raw sonioxReply, language string) (Transcript, error) {
	if raw.Text == nil || raw.Tokens == nil {
		return Transcript{}, failure(CauseInvalidReply)
	}
	out := Transcript{Language: language}
	boundary, previous := true, -1.0
	for _, token := range raw.Tokens {
		text := strings.TrimSpace(token.Text)
		if token.Final != nil && !*token.Final || token.Translated == "translation" {
			return Transcript{}, failure(CauseInvalidReply)
		}
		if text == "" || text == "<end>" || text == "<fin>" {
			boundary = true
			continue
		}
		line, err := token.utterance(text, previous)
		if err != nil {
			return Transcript{}, err
		}
		previous = *token.Start
		if token.Language != "" {
			out.Language = token.Language
		}
		leading := strings.TrimLeftFunc(token.Text, unicode.IsSpace) != token.Text
		if last := len(out.Utterances) - 1; last >= 0 && !boundary && !leading && out.Utterances[last].Speaker == line.Speaker {
			next := &out.Utterances[last]
			next.Text += line.Text
			next.End = max(next.End, line.End)
		} else {
			out.Utterances = append(out.Utterances, line)
		}
		boundary = strings.TrimRightFunc(token.Text, unicode.IsSpace) != token.Text
	}
	if len(out.Utterances) == 0 && strings.TrimSpace(*raw.Text) != "" {
		return Transcript{}, failure(CauseInvalidReply)
	}
	return out, nil
}

func (token sonioxToken) utterance(text string, previous float64) (Utterance, error) {
	if token.Start == nil || token.End == nil || *token.Start < 0 || *token.Start < previous || *token.End < *token.Start {
		return Utterance{}, failure(CauseInvalidReply)
	}
	speaker, err := strconv.Atoi(strings.Trim(string(token.Speaker), `"`))
	if err != nil && len(token.Speaker) > 0 && string(token.Speaker) != "null" || speaker < 0 || speaker > 9999 {
		return Utterance{}, failure(CauseInvalidReply)
	}
	return Utterance{Text: text, Start: *token.Start / 1000, End: *token.End / 1000,
		Speaker: fmt.Sprintf("SPEAKER_%02d", max(speaker-1, 0)), SpeakerFallback: speaker == 0}, nil
}
