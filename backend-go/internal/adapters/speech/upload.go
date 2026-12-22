package speech

import (
	"bytes"
	"context"
	"crypto/tls"
	"encoding/json"
	"errors"
	"io"
	"mime/multipart"
	"net"
	"net/http"
	"net/http/httptrace"
	"net/textproto"
	"strconv"
	"strings"
	"sync/atomic"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// The encrypted base64 result must fit in one Firestore document (1 MiB).
const maxReplyBytes = 700 << 10
const maxErrorReplyBytes = 64 << 10

func newUpload(ctx context.Context, endpoint, key string, in Request) (*http.Request, error) {
	var framing bytes.Buffer
	form := multipart.NewWriter(&framing)
	if err := form.WriteField("speaker_diarization", strconv.FormatBool(!in.DisableDiarization)); err != nil {
		return nil, err
	}
	if hint := ModulateLanguageHint(in.LanguageHint); hint != "" {
		if err := form.WriteField("language", hint); err != nil {
			return nil, err
		}
	}
	filename, contentType := "audio.wav", "audio/wav"
	if bytes.HasPrefix(in.Audio, []byte("fLaC")) {
		filename, contentType = "audio.flac", "audio/flac"
	}
	header := textproto.MIMEHeader{}
	header.Set("Content-Disposition", multipart.FileContentDisposition("upload_file", filename))
	header.Set("Content-Type", contentType)
	if _, err := form.CreatePart(header); err != nil {
		return nil, err
	}
	prefix := framing.Len()
	if err := form.Close(); err != nil {
		return nil, err
	}
	body := io.MultiReader(bytes.NewReader(framing.Bytes()[:prefix]), bytes.NewReader(in.Audio),
		bytes.NewReader(framing.Bytes()[prefix:]))
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint, body)
	if err != nil {
		return nil, err
	}
	req.ContentLength = int64(framing.Len() + len(in.Audio))
	req.Header.Set("Content-Type", form.FormDataContentType())
	req.Header.Set("X-API-Key", key)
	return req, nil
}

func (m *Modulate) upload(
	ctx context.Context, g queue.Guarded, claim reservation, req *http.Request, in Request,
) (Transcript, error) {
	err := m.docs.Fenced(ctx, g, g.Tenant(), func(*docstore.Tx) error { return nil })
	if err != nil {
		return Transcript{}, storeFailure(err)
	}
	var getConn, gotConn atomic.Bool
	trace := &httptrace.ClientTrace{
		GetConn: func(string) { getConn.Store(true) },
		GotConn: func(httptrace.GotConnInfo) { gotConn.Store(true) },
	}
	resp, err := m.http.Do(req.WithContext(httptrace.WithClientTrace(ctx, trace)))
	if err != nil {
		preConn := getConn.Load() && !gotConn.Load()
		return m.uploadTransportFailure(ctx, g, claim, err, preConn)
	}
	body, tooLarge, readErr := readReply(resp)
	if readErr != nil && ctx.Err() != nil {
		return Transcript{}, ctx.Err()
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		cause := rejection(resp.StatusCode, body, in.UseOwnerKey)
		if cause == CauseProviderRateLimit && (tooLarge || readErr != nil) {
			cause = CauseUnresolved
		}
		return Transcript{}, m.reject(ctx, g, claim, cause)
	}
	if tooLarge || readErr != nil {
		return Transcript{}, failure(CauseUnresolved)
	}
	result, err := parseReply(body, in.Language)
	if err != nil {
		return Transcript{}, m.reject(ctx, g, claim, CauseInvalidReply)
	}
	payload, err := json.Marshal(savedReply{Body: body, Language: in.Language})
	if err != nil {
		return Transcript{}, failure(CauseStoreRejected)
	}
	if len(payload) > maxReplyBytes {
		return Transcript{}, failure(CauseUnresolved)
	}
	sealed, err := m.codec.Seal(g.Tenant(), payload)
	if err != nil {
		return Transcript{}, failure(CauseStoreRejected)
	}
	err = m.finish(ctx, g, claim, operationRecord{State: stateComplete, Reply: sealed})
	if err != nil {
		return Transcript{}, err
	}
	return result, nil
}

func (m *Modulate) uploadTransportFailure(ctx context.Context, g queue.Guarded, claim reservation, err error, preConn bool) (Transcript, error) {
	retryable, out := classifyUploadTransport(ctx, err, preConn)
	if !retryable {
		return Transcript{}, out
	}
	if finishErr := m.finish(ctx, g, claim, operationRecord{State: stateRetryable, Cause: string(CauseNotSent)}); finishErr != nil {
		return Transcript{}, finishErr
	}
	return Transcript{}, out
}

// classifyUploadTransport splits a Do error that never left the process from one
// that may have reached the vendor. Cancel and lease loss are returned as-is so
// the queue aborts. Any failure before GotConn (dial, DNS, or TLS handshake
// including peer EOF/reset) or matching requestNotSent is speech_not_sent.
// Post-connection write and read errors stay unresolved: the body may already
// have been sent.
func classifyUploadTransport(ctx context.Context, err error, preConn bool) (bool, error) {
	if ctxErr := ctx.Err(); ctxErr != nil {
		return false, ctxErr
	}
	if errors.Is(err, context.Canceled) || errors.Is(err, queue.ErrLease) {
		return false, err
	}
	if preConn || requestNotSent(err) {
		return true, queue.Classify(err, queue.Retry(CauseNotSent, 0))
	}
	return false, failure(CauseUnresolved)
}

func requestNotSent(err error) bool {
	if _, ok := errors.AsType[*net.DNSError](err); ok {
		return true
	}
	if _, ok := errors.AsType[*tls.RecordHeaderError](err); ok {
		return true
	}
	op, ok := errors.AsType[*net.OpError](err)
	return ok && op.Op == "dial"
}

func readReply(resp *http.Response) ([]byte, bool, error) {
	limit := maxReplyBytes
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		limit = maxErrorReplyBytes
	}
	body, err := io.ReadAll(io.LimitReader(resp.Body, int64(limit)+1))
	if closeErr := resp.Body.Close(); closeErr != nil && err != nil {
		err = errors.Join(err, closeErr)
	}
	return body, len(body) > limit, err
}

func rejection(status int, body []byte, ownerKey bool) queue.Cause {
	switch status {
	case http.StatusUnauthorized, http.StatusForbidden:
		if ownerKey {
			return CauseOwnerKey
		}
		return CauseManagedKey
	case http.StatusPaymentRequired, http.StatusTooManyRequests:
		if ownerKey {
			return CauseOwnerQuota
		}
		if status == http.StatusPaymentRequired || budgetRefusal(body) {
			return CauseProviderBudget
		}
		return CauseProviderRateLimit
	case http.StatusBadRequest, http.StatusRequestEntityTooLarge,
		http.StatusUnsupportedMediaType, http.StatusUnprocessableEntity:
		return CauseInput
	default:
		return CauseUnresolved
	}
}

func budgetRefusal(body []byte) bool {
	text := strings.ToLower(string(body))
	return strings.Contains(text, "monthly usage limit") || strings.Contains(text, "usage limit reached") ||
		strings.Contains(text, "quota exceeded") || strings.Contains(text, "insufficient credits")
}
