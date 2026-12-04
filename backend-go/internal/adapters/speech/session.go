package speech

import (
	"context"
	"net/http"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/queue"
)

// NewReservedModulate reuses the existing Modulate wire client. The caller
// owns the operation in Postgres and uses SendReserved as the only send path.
func NewReservedModulate(key string) *Modulate {
	return &Modulate{
		endpoint: ModulateOrigin + modulatePath, key: key,
		http: &http.Client{
			Timeout:       300 * time.Second,
			CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
		},
	}
}

// SendReserved issues one request. It never retries or uses the Firestore
// operation store. The caller must already have consumed its SQL grant.
func (m *Modulate) SendReserved(ctx context.Context, a queue.Admitting, in Request) (Transcript, error) {
	if err := a.Err(); err != nil {
		return Transcript{}, err
	}
	key, err := m.credential(in)
	if err != nil {
		return Transcript{}, err
	}
	if !validKey(m.key) || in.UseOwnerKey || len(in.Audio) == 0 || len(in.Audio) > maxAudioBytes {
		return Transcript{}, failure(CauseInput)
	}
	req, err := newUpload(ctx, m.endpoint, key, in)
	if err != nil {
		return Transcript{}, failure(CauseInput)
	}
	resp, err := m.http.Do(req)
	if err != nil {
		return Transcript{}, failure(CauseUnresolved)
	}
	body, tooLarge, readErr := readReply(resp)
	if tooLarge || readErr != nil {
		return Transcript{}, failure(CauseUnresolved)
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		return Transcript{}, failure(rejection(resp.StatusCode, body, false))
	}
	return parseReply(body, in.Language)
}
