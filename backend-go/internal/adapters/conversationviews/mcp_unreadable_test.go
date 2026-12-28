package conversationviews

import (
	"context"
	"errors"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/rowfacts"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func TestMCPListUnreadableBounds(t *testing.T) {
	for _, kind := range []string{"bad-cipher", "missing-part", "bad-correction", "missing-correction"} {
		t.Run(kind, func(t *testing.T) {
			f := newListFixture(t, clock.Fixed{T: listNow}, nil)
			since := listNow.Add(-time.Hour)
			seedUnreadableList(t, f, since, kind)
			var counted float64
			f.store.CountUnreadableMCP = func(n float64) { counted += n }
			for _, ingest := range []*time.Time{nil, &since} {
				for _, speech := range []bool{false, true} {
					checkUnreadablePage(t, f, ingest, speech)
				}
			}
			if counted != 4 {
				t.Errorf("counted %v unreadable cards, want one per page pair", counted)
			}
		})
	}
}

func seedUnreadableList(t *testing.T, f listFixture, since time.Time, kind string) {
	t.Helper()
	for i, id := range []string{"first", "row", "last"} {
		at := since.Add(time.Duration(i) * time.Minute)
		card, src := listCardPair(at, id)
		card["created_at"] = listNow.Add(-time.Duration(i) * time.Minute)
		if id == "row" {
			src["deleted_spans"] = []any{mcpDoc{"start": at.Add(8 * time.Second), "end": at.Add(9 * time.Second)}}
			card["user_title"] = "custom title"
			switch kind {
			case "bad-cipher":
				card["data_protection_level"], card["transcript_segments"] = "enhanced", "not-a-cipher"
			case "bad-correction":
				card["has_transcript_corrections"], card["transcript_correction_overlay"] = true, mcpDoc{"bad": 1}
			case "missing-correction":
				card["has_transcript_corrections"] = true
			default:
				key := strings.Repeat("a", 64)
				if kind == "locked-multipart" {
					card["is_locked"] = true
					key = f.partKey(multipartBlob(t, "part"))
				}
				card["data_protection_level"] = "standard"
				card["transcript_segments"] = mcpDoc{"format": multipartFormat, "conversation_id": id,
					"parts": []any{key}, "tail": multipartBlob(t, "tail")}
			}
		}
		seedDetail(t, f.bench, id, card)
		seedDetail(t, f.bench, "src-"+id, src)
	}
}

// Python leaves a locked multipart card with removed time out of both lists.
func TestMCPListLockedUnreadable(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	since := listNow.Add(-time.Hour)
	seedUnreadableList(t, f, since, "locked-multipart")
	f.store.CountUnreadableMCP = func(float64) { t.Error("counted a card that was not returned") }
	call := apitest.CallForTest(t, ownerID)
	for _, ingest := range []*time.Time{nil, &since} {
		for _, speech := range []bool{false, true} {
			q := listQuery(listNow)
			q.Limit, q.Ingested, q.IncludeTranscript = 2, ingest, speech
			page, err := f.store.MCPList(t.Context(), call, q)
			cards := mcpValue[[]mcpDoc](page["conversations"])
			if err != nil || len(cards) != 2 || cards[0]["id"] != "first" || cards[1]["id"] != "last" || page["has_more"] != false {
				t.Errorf("ingest=%v speech=%v: %v, %v", ingest != nil, speech, page, err)
			}
		}
	}
}

// A failed correction read must fail the page, not pass for a bad correction.
func TestCorrectionReadErrors(t *testing.T) {
	for _, err := range []error{errors.New("refused"), &docstore.CallError{Kind: docstore.KindTransient}, context.DeadlineExceeded, readmodel.ErrBudgetExhausted} {
		if errors.Is(correctionReadError(err), errBadCorrection) {
			t.Errorf("%v passed for a bad correction", err)
		}
	}
	got := correctionReadError(rowfacts.ErrOverlay)
	if e, ok := errors.AsType[*apix.Error](got); !errors.Is(got, errBadCorrection) || !ok || e.Status != 503 {
		t.Errorf("bad correction = %v, want a marked 503", got)
	}
}

func checkUnreadablePage(t *testing.T, f listFixture, ingest *time.Time, speech bool) {
	t.Helper()
	call := apitest.CallForTest(t, ownerID)
	q := listQuery(listNow)
	q.Limit, q.Ingested, q.IncludeTranscript = 2, ingest, speech
	page, err := f.store.MCPList(t.Context(), call, q)
	cards := mcpValue[[]mcpDoc](page["conversations"])
	q.Cursor = mcpValue[string](page["next_cursor"])
	if err != nil || len(cards) != 2 || cards[0]["id"] != "first" || cards[1]["id"] != "row" || q.Cursor == "" || page["has_more"] != true {
		t.Errorf("ingest=%v speech=%v: %v, %v", ingest != nil, speech, page, err)
		return
	}
	notes := mcpValue[mcpDoc](cards[1]["structured"])
	if notes["title"] != "" || notes["overview"] != "" || cards[1]["transcript"] != nil || cards[1]["transcript_segments"] != nil {
		t.Errorf("unverified content: %v", cards[1])
	}
	page, err = f.store.MCPList(t.Context(), call, q)
	cards = mcpValue[[]mcpDoc](page["conversations"])
	if err != nil || len(cards) != 1 || cards[0]["id"] != "last" || page["has_more"] != false || speech && cards[0]["total_segments"] != 1 {
		t.Errorf("resume: %v, %v", page, err)
	}
}

func TestMCPListReadFailures(t *testing.T) {
	s := &Store{CountUnreadableMCP: func(float64) { t.Error("counted a failed page") }}
	for _, err := range []error{readmodel.ErrBudgetExhausted, context.DeadlineExceeded, &docstore.CallError{Kind: docstore.KindTransient}} {
		if e, ok := errors.AsType[*apix.Error](s.finishMCPList(1, err)); !ok || e.Status != 503 {
			t.Errorf("read failure %v: got %v, want 503", err, e)
		}
	}
}
