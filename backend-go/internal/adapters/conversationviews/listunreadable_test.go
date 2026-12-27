package conversationviews

import (
	"bytes"
	"compress/zlib"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func (f listFixture) unreadable(field string) float64 {
	return f.counted("omi_apid_conversation_list_unreadable_total", map[string]string{"field": field})
}

func zlibBlob(t *testing.T, text string) []byte {
	t.Helper()
	var buf bytes.Buffer
	w := zlib.NewWriter(&buf)
	if _, err := w.Write([]byte(text)); err != nil {
		t.Fatal(err)
	}
	if err := w.Close(); err != nil {
		t.Fatal(err)
	}
	return buf.Bytes()
}

func damagedTranscript(t *testing.T) map[string]any {
	t.Helper()
	digest := sha256.Sum256(multipartBlob(t, "gone"))
	return map[string]any{"data_protection_level": "standard", "transcript_segments": map[string]any{
		"format": multipartFormat, "conversation_id": "row", "parts": []any{hex.EncodeToString(digest[:])}, "tail": multipartBlob(t, "tail"),
	}}
}

// A row whose multipart part is missing is left out, as Python's prepare_listed_conversation
// does. The page goes on with the row behind it.
func TestListLeavesOutADamagedTranscript(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.capture("row", listNow.Add(-time.Hour), damagedTranscript(t))
	f.capture("older", listNow.Add(-2*time.Hour), nil)
	res := f.poll("")
	if res.Code != http.StatusOK || !strings.Contains(res.Body.String(), `"id":"older"`) || strings.Contains(res.Body.String(), `"id":"row"`) {
		t.Errorf("missing part: %d %s", res.Code, res.Body)
	}
	if f.unreadable(unreadableTranscript) != 1 || f.unreadable(unreadableNotes) != 0 || f.refused(reasonTranscript) != 0 {
		t.Errorf("counted %v transcripts, %v notes, %v refusals", f.unreadable(unreadableTranscript), f.unreadable(unreadableNotes), f.refused(reasonTranscript))
	}
}

// Python leaves out only a multipart transcript. One that decodes to something else than a list
// raises there, and fails the page here too.
func TestListOtherTranscriptThatIsNoListFailsThePage(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.capture("row", listNow.Add(-time.Hour), map[string]any{
		"data_protection_level": "enhanced", "transcript_segments": zlibBlob(t, `"synthetic"`), "transcript_segments_compressed": true,
	})
	if res := f.poll(""); res.Code != http.StatusInternalServerError || f.refused(reasonTranscript) != 1 || f.unreadable(unreadableTranscript) != 0 {
		t.Errorf("%d %s, counted %v refusals, %v left out", res.Code, res.Body, f.refused(reasonTranscript), f.unreadable(unreadableTranscript))
	}
}

// A part that could not be read may be fine: a page without its row would look complete.
func TestListPartReadThatFailsFailsThePage(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	call := apitest.CallForTest(t, ownerID)
	ctx, cancel := context.WithCancel(t.Context())
	var damaged bool
	var got error
	err := f.store.docs.ReadTenant(ctx, call, func(tx docstore.TenantReadTx) error {
		cancel()
		st := readmodel.Stored{ID: "row", Fields: damagedTranscript(t)}
		_, damaged, got = f.store.listTranscript(ctx, tx, ownerID, st, &readmodel.Budget{MaxDocuments: 9}, new(bool))
		return got
	})
	var r refusal
	if err == nil || damaged || !errors.As(got, &r) || r.reason != reasonTranscript {
		t.Errorf("damaged %v, %v, %v", damaged, got, err)
	}
}

// Notes for the summary that do not decode cost the row only the notes, in either encryption
// level, and readable ones stay.
func TestListServesARowWithoutUnreadableNotes(t *testing.T) {
	t.Parallel()
	sealed, err := crypt.New(listSecret).Seal(ownerID, []byte(hex.EncodeToString([]byte("synthetic"))))
	if err != nil {
		t.Fatal(err)
	}
	for name, c := range map[string]struct {
		level string
		notes any
		lost  float64
	}{
		"standard, not packed":    {"standard", []byte("synthetic"), 1},
		"standard, not a list":    {"standard", zlibBlob(t, `"synthetic"`), 1},
		"standard, no value":      {"standard", nil, 1},
		"enhanced, not encrypted": {"enhanced", "synthetic", 1},
		"enhanced, not packed":    {"enhanced", sealed, 1},
		"readable":                {"standard", zlibBlob(t, `[{"note":"kept"}]`), 0},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f := newListFixture(t, clock.Fixed{T: listNow}, nil)
			f.capture("row", listNow.Add(-time.Hour), map[string]any{
				"data_protection_level": c.level, "user_corrections": c.notes, "user_corrections_compressed": true,
			})
			res := f.poll("")
			body := res.Body.String()
			if res.Code != http.StatusOK || !strings.Contains(body, `"id":"row"`) || strings.Contains(body, `"note":"kept"`) != (c.lost == 0) {
				t.Errorf("%d %s", res.Code, body)
			}
			if f.unreadable(unreadableNotes) != c.lost || f.refused(reasonRowprepRaises) != 0 {
				t.Errorf("counted %v notes, %v refusals", f.unreadable(unreadableNotes), f.refused(reasonRowprepRaises))
			}
		})
	}
}

// conversation_headroom can store the notes wrapped in a map, which Python unwraps. Go does not know
// the wrapper, so it must not call these notes damaged: the page fails, as before.
func TestListWrappedNotesAreNotDropped(t *testing.T) {
	t.Parallel()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.capture("row", listNow.Add(-time.Hour), map[string]any{
		"user_corrections": map[string]any{"_omi_binary_zlib_v1": zlibBlob(t, `[{"note":"kept"}]`)}, "user_corrections_compressed": true,
	})
	if res := f.poll(""); res.Code != http.StatusInternalServerError || f.unreadable(unreadableNotes) != 0 {
		t.Errorf("%d %s, counted %v", res.Code, res.Body, f.unreadable(unreadableNotes))
	}
}
