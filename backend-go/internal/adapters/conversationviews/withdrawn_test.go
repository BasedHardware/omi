package conversationviews

import (
	"errors"
	"fmt"
	"maps"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

func withdrawnFixture(t *testing.T) listFixture {
	t.Helper()
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.store.WithMedia(shareIndexStub(ownerID), mixedRecordingObject{})
	return f
}

func (f listFixture) shared() *httptest.ResponseRecorder {
	f.t.Helper()
	res := httptest.NewRecorder()
	f.kit.Handler().ServeHTTP(res, httptest.NewRequestWithContext(f.t.Context(), http.MethodGet, "/v1/conversations/note/shared", nil))
	return res
}

// standalone is a completed card that every reader serves until its owner withdraws it.
func standalone(at time.Time, extra mcpDoc) mcpDoc {
	row := mcpDoc{
		"status": "completed", "source": "omi", "visibility": "public", "folder_id": "work", "arrival_at": at,
		"structured":          mcpDoc{"title": "private title", "overview": "private overview", "category": "other"},
		"transcript_segments": []any{mcpDoc{"id": "a", "text": "private phrase", "speaker": "SPEAKER_00", "is_user": true, "start": 0., "end": 1.}},
	}
	maps.Copy(row, extra)
	return row
}

// bodies is what each reader that answers a page, or a page of one, returns for the note.
func (f listFixture) bodies(call apix.Call) map[string]string {
	f.t.Helper()
	home := f.poll("statuses=completed&limit=10")
	if home.Code != http.StatusOK {
		f.t.Fatalf("home: %d %s", home.Code, home.Body)
	}
	out := map[string]string{"home": home.Body.String()}
	add := func(name string, body any, err error) {
		if err != nil {
			f.t.Fatalf("%s: %v", name, err)
		}
		out[name] = fmt.Sprint(body)
	}
	page, err := f.store.InFolder(f.t.Context(), call, "work", folders.Page{Limit: 10})
	rows := make([]any, len(page))
	for i, view := range page {
		rows[i] = folderObject(f.t, view)
	}
	add("folder", rows, err)
	q := listQuery(listNow)
	q.Limit, q.IncludeTranscript, q.Format = 10, true, "lines"
	list, err := f.store.MCPList(f.t.Context(), call, q)
	add("mcp list", list, err)
	since := listNow.Add(-24 * time.Hour)
	ingest := q
	ingest.Ingested = &since
	list, err = f.store.MCPList(f.t.Context(), call, ingest)
	add("mcp ingest", list, err)
	search := q
	search.Query = "private phrase"
	list, err = f.store.MCPLiteral(f.t.Context(), call, search)
	add("mcp search", list, err)
	batch := q
	batch.IDs = []string{"note"}
	list, err = f.store.MCPBatch(f.t.Context(), call, batch)
	add("mcp batch", list["conversations"], err)
	return out
}

// TestWithdrawnConversationIsGone covers conversation_disclosure.withdrawn on every reader of a
// standalone row: a writer stores true or the time, and either hides the row.
func TestWithdrawnConversationIsGone(t *testing.T) {
	t.Parallel()
	for _, field := range playback.WithdrawalReadFields() {
		for name, value := range map[string]any{"true": true, "timestamp": listNow.Add(-time.Minute)} {
			t.Run(field+"/"+name, func(t *testing.T) {
				t.Parallel()
				f, call := withdrawnFixture(t), apitest.CallForTest(t, ownerID)
				f.capture("note", listNow.Add(-time.Hour), standalone(listNow.Add(-time.Hour), mcpDoc{field: value}))
				f.checkGone(call)
				for reader, body := range f.bodies(call) {
					if strings.Contains(body, "private") || strings.Contains(body, "note") && reader != "mcp batch" {
						t.Errorf("%s served it: %.400s", reader, body)
					}
				}
			})
		}
	}
}

func (f listFixture) checkGone(call apix.Call) {
	f.t.Helper()
	t := f.t
	// The detail (D1) and the status poll (P1, P2) share a route.
	for _, query := range []string{"", poll, "include_discarded=true"} {
		if res := f.detail("note", query); res.Code != http.StatusNotFound || strings.Contains(res.Body.String(), "private") {
			t.Errorf("detail ?%s: %d %s", query, res.Code, res.Body)
		}
	}
	if res := f.shared(); res.Code != http.StatusNotFound {
		t.Errorf("shared: %d %s", res.Code, res.Body)
	}
	public := apixtest.NewCall(t.Context(), t, apixtest.Spec{Principal: apix.Principal{Class: apix.AuthNone}})
	if row, err := f.store.Shared(t.Context(), public, "note"); row.ID != "" || !errors.Is(err, conversations.ErrPrivate) {
		t.Errorf("shared store: %v", err)
	}
	if _, err := f.store.ReadDetail(t.Context(), call, "note", true); !errors.Is(err, ErrMissing) {
		t.Errorf("owner detail: %v", err)
	}
	var missing *folders.ConversationNotFoundError
	if err := f.store.CheckMove(t.Context(), call, "note"); !errors.As(err, &missing) {
		t.Errorf("move: %v", err)
	}
	read := conversations.DetailRead{ID: "note"}
	if _, err := f.store.Photos(t.Context(), call, read); !errors.Is(err, ErrMissing) {
		t.Errorf("photos: %v", err)
	}
	if _, err := f.store.Transcripts(t.Context(), call, read); !errors.Is(err, ErrMissing) {
		t.Errorf("transcripts: %v", err)
	}
	if found, err := f.store.Recording(t.Context(), call, "note"); found || !errors.Is(err, ErrMissing) {
		t.Errorf("recording: %t %v", found, err)
	}
	for _, format := range []string{"lines", ""} {
		q := listQuery(listNow)
		q.ID, q.Format = "note", format
		_, err := f.store.MCPDetail(t.Context(), call, q)
		if refused, ok := errors.AsType[*apix.Error](err); !ok || refused.Status != http.StatusNotFound {
			t.Errorf("mcp detail %q: %v", format, err)
		}
	}
}

func TestUnsetWithdrawalChangesNothing(t *testing.T) {
	t.Parallel()
	for name, value := range map[string]any{"false": false, "null": nil, "absent": docstore.DeleteField} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f, call := withdrawnFixture(t), apitest.CallForTest(t, ownerID)
			row := standalone(listNow.Add(-time.Hour), nil)
			if value != docstore.DeleteField {
				for _, field := range playback.WithdrawalReadFields() {
					row[field] = value
				}
			}
			f.capture("note", listNow.Add(-time.Hour), row)
			for _, query := range []string{"", poll} {
				if res := f.detail("note", query); res.Code != http.StatusOK || !strings.Contains(res.Body.String(), "private phrase") {
					t.Errorf("detail ?%s: %d %s", query, res.Code, res.Body)
				}
			}
			if res := f.shared(); res.Code != http.StatusOK || !strings.Contains(res.Body.String(), "private phrase") {
				t.Errorf("shared: %d %s", res.Code, res.Body)
			}
			if err := f.store.CheckMove(t.Context(), call, "note"); err != nil {
				t.Errorf("move: %v", err)
			}
			if found, err := f.store.Recording(t.Context(), call, "note"); !found || err != nil {
				t.Errorf("recording: %t %v", found, err)
			}
			for reader, body := range f.bodies(call) {
				if !strings.Contains(body, "private") || strings.Contains(body, "v3_owner_deleted") {
					t.Errorf("%s: %.400s", reader, body)
				}
			}
		})
	}
}

// Python checks the withdrawal before the plan, so a locked row answers 404 and not 402.
func TestWithdrawnBeforeLocked(t *testing.T) {
	t.Parallel()
	f, call := withdrawnFixture(t), apitest.CallForTest(t, ownerID)
	at := listNow.Add(-time.Hour)
	f.capture("note", at, standalone(at, mcpDoc{"is_locked": true}))
	if res := f.detail("note", ""); res.Code != http.StatusPaymentRequired {
		t.Fatalf("locked detail: %d %s", res.Code, res.Body)
	}
	f.capture("note", at, standalone(at, mcpDoc{"is_locked": true, "v3_owner_deleted": at}))
	f.checkGone(call)
	for reader, body := range f.bodies(call) {
		if strings.Contains(body, "private") || strings.Contains(body, "paid_plan") || strings.Contains(body, "note") && reader != "mcp batch" {
			t.Errorf("%s served it: %.4000s", reader, body)
		}
	}
}

// A merged donor leads to its survivor. Withdrawing the survivor hides both.
func TestWithdrawnSurvivorHidesItsDonor(t *testing.T) {
	t.Parallel()
	f := withdrawnFixture(t)
	at := listNow.Add(-time.Hour)
	f.capture("donor", at, mcpDoc{"deleted": true, "sync_merged_into": "note"})
	for _, tc := range []struct {
		value any
		want  int
	}{{false, http.StatusOK}, {true, http.StatusNotFound}, {at, http.StatusNotFound}} {
		f.capture("note", at, standalone(at, mcpDoc{"v3_owner_deleted": tc.value}))
		if res := f.detail("donor", poll); res.Code != tc.want {
			t.Errorf("%v: %d %s", tc.value, res.Code, res.Body)
		}
	}
}

// The live capture poll reads a raw recording that is still in progress.
func TestWithdrawnCaptureLeavesThePoll(t *testing.T) {
	t.Parallel()
	f := withdrawnFixture(t)
	at := listNow.Add(-time.Minute)
	for _, tc := range []struct {
		value any
		gone  bool
	}{{false, false}, {true, true}, {at, true}} {
		f.capture("live", at, mcpDoc{"recording": true, "v3_owner_deleted": tc.value})
		res := f.poll("")
		if res.Code != http.StatusOK || (strings.TrimSpace(res.Body.String()) == "[]") != tc.gone {
			t.Errorf("%v: %d %s", tc.value, res.Code, res.Body)
		}
	}
}

// Python drops a withdrawn row after it pages, so the row keeps its place: the page is short,
// it still has more, and its cursor leads past the row.
func TestWithdrawnRowKeepsItsPlace(t *testing.T) {
	t.Parallel()
	f, call := withdrawnFixture(t), apitest.CallForTest(t, ownerID)
	for i, id := range []string{"first", "gone", "last"} {
		at := listNow.Add(-time.Duration(i+1) * time.Hour)
		extra := mcpDoc{}
		if id == "gone" {
			extra["v3_owner_deleted"] = listNow
		}
		f.capture(id, at, standalone(at, extra))
	}
	const query = "statuses=completed&limit=2&offset=0"
	page := f.poll(query)
	token := page.Header().Get("X-Omi-Next-Cursor")
	if body := page.Body.String(); page.Code != 200 || token == "" || !strings.Contains(body, `"id":"first"`) || strings.Contains(body, `"id":"gone"`) || strings.Contains(body, `"id":"last"`) {
		t.Fatalf("first page %d %q: %.400s", page.Code, token, body)
	}
	if next := f.poll(query + "&cursor=" + token); next.Code != 200 || !strings.Contains(next.Body.String(), `"id":"last"`) {
		t.Fatalf("next page %d: %.400s", next.Code, next.Body)
	}
	for offset, want := range []string{"first", "", "last"} {
		rows, err := f.store.InFolder(t.Context(), call, "work", folders.Page{Limit: 1, Offset: offset})
		if err != nil || len(rows) > 1 || (len(rows) == 1) != (want != "") || len(rows) == 1 && folderObject(t, rows[0])["id"] != want {
			t.Errorf("folder offset %d: %v %v", offset, rows, err)
		}
	}
}

// TestWithdrawnSourceWithholdsItsSpeech marks one source of a card merged by hand. Its words and
// the summary made from them go, what the other source said stays for the owner, and the public
// link, which cannot show a reduced card, answers 404.
func TestWithdrawnSourceWithholdsItsSpeech(t *testing.T) {
	t.Parallel()
	for _, field := range playback.WithdrawalReadFields() {
		for name, value := range map[string]any{"true": true, "timestamp": listNow.Add(-time.Minute)} {
			t.Run(field+"/"+name, func(t *testing.T) {
				t.Parallel()
				f, call := withdrawnFixture(t), apitest.CallForTest(t, ownerID)
				at := listNow.Add(-time.Hour)
				card, rec := mergedPair(at, "note")
				f.capture("note", at, card)
				f.capture("src-note", at, rec)
				origin := mcpDoc{"deleted": true, "sync_merged_into": "note", "transcript_segments": []any{}}
				f.capture("plain-note", at, origin)
				f.checkMerged(call, true)
				origin[field] = value
				f.capture("plain-note", at, origin)
				f.checkMerged(call, false)
				delete(origin, field)
				f.capture("plain-note", at, origin)

				// The recording spans the whole card, so nothing of it is left.
				rec[field] = value
				f.capture("src-note", at, rec)
				if res := f.detail("note", poll); res.Code != http.StatusNotFound {
					t.Errorf("recording withdrawn: %d %s", res.Code, res.Body)
				}
				for reader, body := range f.bodies(call) {
					if strings.Contains(body, "phrase") || strings.Contains(body, "summary") {
						t.Errorf("recording withdrawn, %s: %.400s", reader, body)
					}
				}
			})
		}
	}
}

// checkMerged expects each owner reader to serve the surviving line, and the other source's line
// and the summary only while the card is whole.
func (f listFixture) checkMerged(call apix.Call, whole bool) {
	f.t.Helper()
	bodies := f.bodies(call)
	delete(bodies, "mcp search")
	bodies["detail"] = f.detail("note", "").Body.String()
	bodies["poll"] = f.detail("note", poll).Body.String()
	for reader, body := range bodies {
		if !strings.Contains(body, "surviving phrase") || strings.Contains(body, "private phrase") != whole || strings.Contains(body, "private summary") != whole {
			f.t.Errorf("%s whole=%t: %.600s", reader, whole, body)
		}
	}
	want := http.StatusOK
	if !whole {
		want = http.StatusNotFound
	}
	if res := f.shared(); res.Code != want {
		f.t.Errorf("shared whole=%t: %d %s", whole, res.Code, res.Body)
	}
}

// TestWithdrawnRecordingHidesItsCard covers a card cut from one recording: withdrawing the
// recording leaves the card nothing to show.
func TestWithdrawnRecordingHidesItsCard(t *testing.T) {
	t.Parallel()
	for name, value := range map[string]any{"true": true, "timestamp": listNow.Add(-time.Minute)} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f, call := withdrawnFixture(t), apitest.CallForTest(t, ownerID)
			at := listNow.Add(-time.Hour)
			card, rec := listCardPair(at, "note")
			card["v3_derived"] = true
			maps.Copy(card, standalone(at, nil))
			f.capture("note", at, card)
			f.capture("src-note", at, rec)
			if res := f.detail("note", ""); res.Code != http.StatusOK || !strings.Contains(res.Body.String(), "private phrase") {
				t.Fatalf("before: %d %s", res.Code, res.Body)
			}
			rec["v3_owner_deleted"] = value
			f.capture("src-note", at, rec)
			for _, query := range []string{"", poll} {
				if res := f.detail("note", query); res.Code != http.StatusNotFound {
					t.Errorf("detail ?%s: %d %s", query, res.Code, res.Body)
				}
			}
			if res := f.shared(); res.Code != http.StatusNotFound {
				t.Errorf("shared: %d %s", res.Code, res.Body)
			}
			for reader, body := range f.bodies(call) {
				if strings.Contains(body, "private") {
					t.Errorf("%s served it: %.4000s", reader, body)
				}
			}
			if found, err := f.store.Recording(t.Context(), call, "src-note"); found || !errors.Is(err, ErrMissing) {
				t.Errorf("recording: %t %v", found, err)
			}
			err := f.bench.Store.ReadTenant(t.Context(), call, func(tx docstore.TenantReadTx) error {
				row := maps.Clone(card)
				row["id"] = "note"
				if disclosure.New(tx, ownerID).PreviewAllowed(row) {
					t.Error("the note was authorized without its recording")
				}
				return nil
			})
			if err != nil {
				t.Fatal(err)
			}
		})
	}
}
