package speech

import (
	"context"
	"errors"
	"net/http"
	"net/http/httptrace"
	"sync"
	"syscall"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// NewReservedModulate reuses the existing Modulate wire client. The caller
// owns the operation in Postgres and uses SendReserved as the only send path.
func NewReservedModulate(key string, observe429 func()) *Modulate {
	return &Modulate{
		endpoint: ModulateOrigin + modulatePath, key: key, observe429: observe429,
		http: &http.Client{
			Timeout:       300 * time.Second,
			CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
		},
	}
}

// Only the audio request carries this trace. A completed write says nothing
// about the status of the reply or whether the provider charged for it.
func (in Request) traceUpload(ctx context.Context) context.Context {
	if in.ObserveUpload == nil {
		return ctx
	}
	written := sync.OnceFunc(in.ObserveUpload)
	return httptrace.WithClientTrace(ctx, &httptrace.ClientTrace{WroteRequest: func(info httptrace.WroteRequestInfo) {
		if info.Err == nil {
			written()
		}
	}})
}

// SendReserved issues one request. It never retries or uses the Firestore
// operation store. The caller must already have consumed its SQL grant.
func (m *Modulate) SendReserved(ctx context.Context, a queue.Admitting, in Request) (Transcript, error) {
	if err := ctx.Err(); err != nil {
		return Transcript{}, unbilledSendError{err}
	}
	if err := a.Err(); err != nil {
		return Transcript{}, unbilledSendError{err}
	}
	key, err := m.credential(in)
	if err != nil {
		return Transcript{}, unbilledSendError{err}
	}
	if !validKey(m.key) || in.UseOwnerKey || len(in.Audio) == 0 || len(in.Audio) > maxAudioBytes {
		return Transcript{}, unbilledSendError{failure(CauseInput)}
	}
	req, err := newUpload(in.traceUpload(ctx), m.endpoint, key, in)
	if err != nil {
		return Transcript{}, unbilledSendError{failure(CauseInput)}
	}
	resp, err := m.http.Do(req)
	if err != nil {
		return Transcript{}, lostReply(ctx)
	}
	if resp.StatusCode == http.StatusTooManyRequests && m.observe429 != nil {
		m.observe429()
	}
	body, tooLarge, readErr := readReply(resp)
	if (tooLarge || readErr != nil) && resp.StatusCode < 400 {
		return Transcript{}, lostReply(ctx)
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		err := failure(rejection(resp.StatusCode, body, false))
		if resp.StatusCode == http.StatusPaymentRequired || resp.StatusCode == http.StatusTooManyRequests {
			err = unbilledSendError{err}
		}
		return Transcript{}, reservedStatus(resp.StatusCode, err)
	}
	return parseReply(body, in.Language)
}

func unresolvedSend(ctx context.Context) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	return failure(CauseUnresolved)
}

type unbilledSendError struct{ error }

func (e unbilledSendError) Unwrap() error { return e.error }

// ReservedSendMayBePaid distinguishes an explicit no-charge refusal from a
// call whose incomplete response cannot rule out spend.
func ReservedSendMayBePaid(err error) bool {
	var unpaid unbilledSendError
	return !errors.As(err, &unpaid)
}

type throttledError struct{ error }

func (e throttledError) Unwrap() error { return e.error }

// Keep retry eligibility independent of billing and the vendor's diagnostic text.
func reservedStatus(status int, err error) error {
	if status == http.StatusTooManyRequests {
		return throttledError{err}
	}
	if status >= 500 && status < 600 {
		return lostReplyError{err}
	}
	return err
}

// ReservedSendError accepts only transient failures. In particular an unknown
// 4xx, even with an unreadable response body, must never qualify.
func ReservedSendError(err error) bool {
	var lost lostReplyError
	var limited throttledError
	return errors.As(err, &limited) || errors.As(err, &lost) || errors.Is(err, context.DeadlineExceeded) || errors.Is(err, context.Canceled) ||
		errors.Is(err, syscall.ECONNREFUSED) || errors.Is(err, ErrJobPending)
}
