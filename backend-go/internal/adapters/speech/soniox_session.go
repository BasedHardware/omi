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

// sonioxStepTimeout bounds one poll, transcript read or DELETE, so a hung reply
// leaves the rest of the call's budget for another try. Uploads and the paid
// create have only the caller's deadline and the transport's stage limits.
const sonioxStepTimeout = 20 * time.Second

// SonioxStaging durably holds each remote Soniox path until its DELETE is
// confirmed, so a crash or database outage cannot strand the vendor copy.
type SonioxStaging interface {
	CheckSonioxPost(ctx context.Context, a queue.Admitting, key string) error
	RecordSonioxStaging(ctx context.Context, path string) error
	ForgetSonioxStaging(ctx context.Context, path string) error
	// RecordVendorJob saves the paid job on its chunk, so another call can resume it.
	RecordVendorJob(ctx context.Context, a queue.Admitting, key, token, job string) error
	DueSonioxStaging(ctx context.Context, limit int) ([]string, error)
}

// ReservedSoniox submits and polls Soniox work backed by a compute reservation.
type ReservedSoniox struct {
	// observe429 counts each reserved HTTP rejection before any retry.
	observe429 func()
	staging    SonioxStaging
	origin     string
	key        string
	http       *http.Client
	clock      clock.Clock
	logger     *slog.Logger
}

// NewReservedSoniox constructs a Soniox client for reserved calls.
func NewReservedSoniox(key string, clk clock.Clock, logger *slog.Logger, staging SonioxStaging, observe429 func()) *ReservedSoniox {
	return &ReservedSoniox{origin: sonioxOrigin, key: key, clock: clk, logger: logger, staging: staging, observe429: observe429, http: &http.Client{
		Transport:     modulateTransport(),
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}}
}

type sonioxState struct {
	Duration json.RawMessage `json:"audio_duration_ms"`
	ID       string          `json:"id"`
	Status   string          `json:"status"`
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
	if !validKey(s.key) || s.staging == nil || in.UseOwnerKey || len(in.Audio) == 0 || len(in.Audio) > maxAudioBytes {
		return Transcript{}, unbilledSendError{failure(CauseInput)}
	}
	call, cancel := context.WithTimeout(ctx, 120*time.Second)
	defer cancel()
	if in.Job != "" {
		return s.resumeJob(ctx, call, in)
	}
	fileID, err := s.stageFile(ctx, call, a, in)
	if err != nil {
		return Transcript{}, err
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
	var transcription sonioxState
	// Only an explicit unbilled 429 rate-limit refusal may retry within the call budget.
	sendErr := s.createTranscription(call, a, in, payload, &transcription)
	if sendErr != nil {
		return Transcript{}, sendErr
	}
	id, err := uuid.Parse(transcription.ID)
	if err != nil {
		return Transcript{}, failure(CauseInvalidReply)
	}
	path = "/transcriptions/" + id.String()
	if recordErr := s.staging.RecordSonioxStaging(call, path); recordErr != nil {
		// The paid transcript cannot be tracked. The deferred release removes
		// both copies and the caller settles a paid failure.
		return Transcript{}, failure(CauseStoreUnavailable)
	}
	saved := s.staging.RecordVendorJob(call, a, in.ChunkKey, in.Reservation, path) == nil
	out, err := s.readTranscript(call, path, transcription, in.Language)
	if err != nil {
		if saved && call.Err() != nil {
			handedOff = true
			return Transcript{}, errors.Join(ErrJobPending, err)
		}
		return Transcript{}, err
	}
	out.Release = release
	handedOff = true
	return out, nil
}

// resumeJob reads a job an earlier call started. The staging sweep removes the
// job's audio file.
func (s *ReservedSoniox) resumeJob(ctx, call context.Context, in Request) (Transcript, error) {
	id, found := strings.CutPrefix(in.Job, "/transcriptions/")
	if parsed, err := uuid.Parse(id); err != nil || !found || parsed.String() != id {
		return Transcript{}, failure(CauseInput)
	}
	out, err := s.readTranscript(call, in.Job, sonioxState{Status: "processing"}, in.Language)
	if err != nil {
		if call.Err() != nil {
			return Transcript{}, errors.Join(ErrJobPending, err)
		}
		s.remove(ctx, in.Job)
		return Transcript{}, err
	}
	out.Release = func() { s.remove(ctx, in.Job) }
	return out, nil
}

// stageFile uploads the audio and persists the remote path before anything can
// lose it. Without the record it removes the upload; no paid call was made.
func (s *ReservedSoniox) stageFile(ctx, call context.Context, a queue.Admitting, in Request) (uuid.UUID, error) {
	var framing bytes.Buffer
	form := multipart.NewWriter(&framing)
	if _, err := form.CreateFormFile("file", "capture.wav"); err != nil {
		return uuid.Nil, unbilledSendError{failure(CauseInput)}
	}
	prefix := framing.Len()
	if err := form.Close(); err != nil {
		return uuid.Nil, unbilledSendError{failure(CauseInput)}
	}
	body := io.MultiReader(bytes.NewReader(framing.Bytes()[:prefix]), bytes.NewReader(in.Audio),
		bytes.NewReader(framing.Bytes()[prefix:]))
	if err := s.staging.CheckSonioxPost(call, a, in.ChunkKey); err != nil {
		return uuid.Nil, unbilledSendError{err}
	}
	var file sonioxState
	if err := s.call(call, http.MethodPost, "/files", form.FormDataContentType(), body, &file); err != nil {
		return uuid.Nil, unbilledSendError{err}
	}
	fileID, err := uuid.Parse(file.ID)
	if err != nil {
		return uuid.Nil, unbilledSendError{failure(CauseInvalidReply)}
	}
	if recordErr := s.staging.RecordSonioxStaging(call, "/files/"+fileID.String()); recordErr != nil {
		s.remove(ctx, "/files/"+fileID.String())
		return uuid.Nil, unbilledSendError{failure(CauseStoreUnavailable)}
	}
	return fileID, nil
}

type rateLimitedError struct{ error }

func (e rateLimitedError) Unwrap() error { return e.error }

func isRateLimited(err error) bool {
	var rl rateLimitedError
	return errors.As(err, &rl)
}

// ErrJobPending marks a call that ended before a saved Soniox job did. The job
// stays at Soniox, so sending the same chunk with Request.Job costs nothing more.
var ErrJobPending = errors.New("soniox job still pending")

// lostReplyError is a 5xx or a dropped connection. A poll may ask again: the
// job it reads is already paid for.
type lostReplyError struct{ error }

func (e lostReplyError) Unwrap() error { return e.error }

func pollAgain(err error) bool {
	var lost lostReplyError
	return isRateLimited(err) || errors.As(err, &lost)
}

func (s *ReservedSoniox) createTranscription(call context.Context, a queue.Admitting, in Request, payload []byte, dst *sonioxState) error {
	delay := time.Second
	for {
		if err := s.staging.CheckSonioxPost(call, a, in.ChunkKey); err != nil {
			return unbilledSendError{err}
		}
		err := s.call(call, http.MethodPost, "/transcriptions", "application/json", bytes.NewReader(payload), dst)
		if in.FinalTry || err == nil || !isRateLimited(err) || ReservedSendMayBePaid(err) {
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
		// An earlier poll cannot vouch for the length of the completed job.
		transcription.Duration = nil
		if err := s.call(call, http.MethodGet, path, "", nil, &transcription); err != nil {
			if pollAgain(err) {
				continue
			}
			return Transcript{}, err
		}
	}
	var result sonioxReply
	for {
		err := s.call(call, http.MethodGet, path+"/transcript", "", nil, &result)
		if err == nil {
			out, parseErr := sonioxTranscript(result, language)
			out.AudioDurationMS = reportedDuration(transcription.Duration)
			return out, parseErr
		}
		if !pollAgain(err) {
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

// lostReply reports the caller's own deadline or cancellation as itself.
func lostReply(ctx context.Context) error {
	if ctx.Err() != nil {
		return ctx.Err()
	}
	return lostReplyError{unresolvedSend(ctx)}
}

func (s *ReservedSoniox) call(ctx context.Context, method, path, contentType string, body io.Reader, dst any) error {
	step := ctx
	if method != http.MethodPost {
		var cancel context.CancelFunc
		step, cancel = context.WithTimeout(ctx, sonioxStepTimeout)
		defer cancel()
	}
	req, err := http.NewRequestWithContext(step, method, s.origin+path, body)
	if err != nil {
		return failure(CauseInput)
	}
	req.Header.Set("Authorization", "Bearer "+s.key)
	if contentType != "" {
		req.Header.Set("Content-Type", contentType)
	}
	resp, err := s.http.Do(req)
	if err != nil {
		return lostReply(ctx)
	}
	if resp.StatusCode == http.StatusTooManyRequests && s.observe429 != nil {
		s.observe429()
	}
	raw, oversized, readErr := readReply(resp)
	if readErr != nil && resp.StatusCode < 400 {
		return lostReply(ctx)
	}
	if oversized && resp.StatusCode < 400 {
		return unresolvedSend(ctx)
	}
	if method == http.MethodDelete && resp.StatusCode == http.StatusNotFound {
		return nil
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return refusedCall(method, path, resp.StatusCode, raw)
	}
	if dst != nil && json.Unmarshal(raw, dst) != nil {
		return failure(CauseInvalidReply)
	}
	return nil
}

// refusedCall marks which refusals may still have an answer and which cost nothing.
func refusedCall(method, path string, status int, raw []byte) error {
	cause := rejection(status, raw, false)
	err := failure(cause)
	if cause == CauseProviderRateLimit {
		err = rateLimitedError{err}
	}
	err = reservedStatus(status, err)
	if path == "/transcriptions" && method == http.MethodPost &&
		(status == http.StatusPaymentRequired || status == http.StatusTooManyRequests) {
		err = unbilledSendError{err}
	}
	return err
}

func (s *ReservedSoniox) remove(ctx context.Context, path string) {
	cleanup, cancel := pg.Cleanup(ctx, 5*time.Second)
	defer cancel()
	if err := s.removeTracked(cleanup, path); err != nil && s.logger != nil {
		s.logger.Warn("could not remove Soniox staging data")
	}
}

// removeTracked forgets a staging record only after Soniox confirmed the
// DELETE. A 404 counts, so a retry after a lost acknowledgement completes.
func (s *ReservedSoniox) removeTracked(ctx context.Context, path string) error {
	if err := s.call(ctx, http.MethodDelete, path, "", nil, nil); err != nil {
		return err
	}
	return s.staging.ForgetSonioxStaging(ctx, path)
}

// SweepStaging retries DELETEs for paths whose pass ended without removing
// them: a crash, a lost database, or a failed DELETE. Each pass is bounded.
func (s *ReservedSoniox) SweepStaging(ctx context.Context) error {
	if s.staging == nil {
		return failure(CauseInput)
	}
	paths, err := s.staging.DueSonioxStaging(ctx, 20)
	if err != nil {
		return err
	}
	var errs []error
	for _, path := range paths {
		call, cancel := context.WithTimeout(ctx, 5*time.Second)
		errs = append(errs, s.removeTracked(call, path))
		cancel()
	}
	return errors.Join(errs...)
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
			out.Utterances[last].join(line)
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

// join adds the next token of the same word. One token without a speaker
// leaves the whole word's speaker uncertain.
func (u *Utterance) join(next Utterance) {
	u.Text += next.Text
	u.SpeakerFallback = u.SpeakerFallback || next.SpeakerFallback
	u.End = max(u.End, next.End)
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
		Speaker: fmt.Sprintf("SPEAKER_%02d", max(speaker-1, 0)), SpeakerFallback: speaker == 0,
		Language: token.Language}, nil
}
