package syncreceipts

import (
	"errors"
	"strings"
	"testing"

	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func TestSessionAdmissionRequiresCommittedManifest(t *testing.T) {
	c := apitest.CallForTest(t, "owner")
	a := session.IdempotencyKey(strings.Repeat("a", 64))
	b := session.IdempotencyKey(strings.Repeat("b", 64))
	d := session.UploadDetails{ContentID: strings.Repeat("c", 64), EngineEpoch: 1, Files: 1, Lane: "fresh", Keys: []session.IdempotencyKey{a, b}}
	handle := session.UploadHandle(d.Keys)
	first, second := session.Chunk{UID: "owner", Key: a}, session.Chunk{UID: "owner", Key: b}
	for _, tc := range []session.UploadReceipt{
		{Handle: handle},
		{Handle: handle, Chunks: []session.Chunk{first}},
		{Handle: handle, Chunks: []session.Chunk{first, first}},
		{Handle: handle, Chunks: []session.Chunk{first, {UID: "foreign", Key: b}}},
		{Handle: a.UploadID(), Chunks: []session.Chunk{first, second}},
	} {
		if _, err := Admission(c, d, tc); !errors.Is(err, api.ErrUnavailable) {
			t.Errorf("accepted unbound receipt: %+v", tc)
		}
	}
	for _, inserted := range []bool{true, false} {
		got, err := Admission(c, d, session.UploadReceipt{Handle: handle, Chunks: []session.Chunk{second, first}, Inserted: inserted})
		if err != nil || got.ContentID != d.ContentID || got.Status.JobID != handle || got.Status.Segments != 2 ||
			got.Status.State != "queued" || got.Status.Poll == nil || *got.Status.Poll != 3000 {
			t.Fatalf("committed upload: %+v %v", got, err)
		}
	}
}
