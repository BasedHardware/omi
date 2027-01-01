package conversationviews

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/disclosure"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

func mergedPair(at time.Time, id string) (mcpDoc, mcpDoc) {
	card, rec := listCardPair(at, id)
	part := func(key, kind string, a, b int) mcpDoc {
		return mcpDoc{"id": key, "speech": kind, "started_at": at.Add(time.Duration(a) * time.Second).Format(time.RFC3339Nano), "finished_at": at.Add(time.Duration(b) * time.Second).Format(time.RFC3339Nano)}
	}
	left, right := "plain-"+id, "prior-"+id
	card["id"], card["source"], card["visibility"], card["folder_id"] = id, "omi", "public", "work"
	card["merge_target_job_id"], card["v3_derived"] = "job", true
	card["external_data"] = mcpDoc{"merge_metadata": mcpDoc{"source_conversation_ids": []any{left, right}, "source_details": []any{part(left, "ordinary", 0, 1), part(right, "v3", 3, 4)}}}
	card["structured"] = mcpDoc{"title": "private summary", "overview": "private summary"}
	card["transcript_segments"] = []any{
		mcpDoc{"id": "a", "text": "private phrase", "speaker": "SPEAKER_00", "is_user": true, "start": 0., "end": 1.},
		mcpDoc{"id": "b", "text": "surviving phrase", "speaker": "SPEAKER_00", "is_user": true, "start": 3., "end": 4.}}
	rec["claims"] = []any{mcpDoc{"conversation_id": id, "start": at.Add(3 * time.Second), "end": at.Add(4 * time.Second)}}
	return card, rec
}

func TestMixedMergeReads(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.store.WithMedia(shareIndexStub(ownerID), nil)
	call := apitest.CallForTest(t, ownerID)
	at := listNow.Add(-time.Hour)
	card, rec := mergedPair(at, "note")
	f.capture("note", at, card)
	f.capture("src-note", at, rec)
	q := listQuery(listNow)
	q.IncludeTranscript, q.Format = true, "lines"
	shared := func() *httptest.ResponseRecorder {
		res := httptest.NewRecorder()
		f.kit.Handler().ServeHTTP(res, httptest.NewRequestWithContext(t.Context(), http.MethodGet, "/v1/conversations/note/shared", nil))
		return res
	}
	for _, cut := range []bool{false, true} {
		if cut {
			f.seed("deleted_conversations/plain-note", mcpDoc{"id": "plain-note"})
		}
		check := func(surface string, body any, err error) {
			t.Helper()
			text := fmt.Sprint(body)
			if err != nil || !strings.Contains(text, "surviving phrase") || strings.Contains(text, "private phrase") == cut || cut && strings.Contains(text, "private summary") ||
				strings.HasPrefix(surface, "mcp") && (strings.Contains(text, "merge_metadata") || strings.Contains(text, "merge_target_job_id")) {
				t.Errorf("%s cut=%v err=%v body=%.800s", surface, cut, err, text)
			}
		}
		detail := f.detail("note", "")
		check("detail", detail.Body.String(), nil)
		owner, err := f.store.ReadDetail(t.Context(), call, "note", false)
		check("owner", owner, err)
		public := shared()
		if cut && public.Code != 404 {
			t.Errorf("shared %d", public.Code)
		} else if !cut {
			check("public", public.Body.String(), nil)
		}
		home := f.poll("statuses=completed&limit=10")
		check("home", home.Body.String(), nil)
		page, err := f.store.InFolder(t.Context(), call, "work", folders.Page{Limit: 10})
		if err != nil || len(page) != 1 {
			t.Fatalf("folder count %d, %v", len(page), err)
		}
		check("folder", folderObject(t, page[0]), nil)
		list, err := f.store.MCPList(t.Context(), call, q)
		check("mcp list", list, err)
		query := q
		query.ID = "note"
		one, err := f.store.MCPDetail(t.Context(), call, query)
		check("mcp detail", one, err)
		query.Query = "private phrase"
		matches, err := f.store.MCPLiteral(t.Context(), call, query)
		if err != nil || strings.Contains(fmt.Sprint(matches), "private phrase") == cut {
			t.Errorf("search %v %v", matches, err)
		}
	}
}

func TestMixedHomeBudget(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	var rows []readmodel.Row
	for _, id := range []string{"a", "b", "c"} {
		row, rec := mergedPair(listNow, id)
		rows = append(rows, row)
		f.capture("src-"+id, listNow, rec)
	}
	f.seed("deleted_conversations/plain-b", mcpDoc{"id": "plain-b"})
	for _, limit := range []int{12, 13} {
		b := readmodel.Budget{MaxDocuments: limit, ReadDeadline: listNow.Add(time.Minute)}
		err := f.bench.Store.ReadTenant(t.Context(), apitest.CallForTest(t, ownerID), func(tx docstore.TenantReadTx) error {
			shown := rows
			refill, err := f.store.homeDisclosure(tx, ownerID).project(shown, &b)
			if err != nil {
				return err
			}
			if refill || len(shown) != 3 || strings.Count(fmt.Sprint(shown), "private phrase") != 2 || b.Charged != 13 {
				t.Fatalf("home %d, %d", len(shown), b.Charged)
			}
			return nil
		})
		if limit == 12 && (!errors.Is(err, disclosure.ErrUnread) || !errors.Is(err, readmodel.ErrBudgetExhausted)) || limit == 13 && err != nil {
			t.Fatalf("limit %d: %v", limit, err)
		}
	}
}

func TestMixedSyncCopyEvidence(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	card, rec := mergedPair(listNow, "sync-note")
	f.capture("src-sync-note", listNow, rec)
	line, ok := card["transcript_segments"].([]any)
	if !ok {
		t.Fatal("missing lines")
	}
	first, ok := line[0].(mcpDoc)
	if !ok {
		t.Fatal("missing sync segment")
	}
	first["speaker_id_scope"] = "sync:unit"
	f.seed("conversations/other", mcpDoc{"deleted_spans": []any{mcpDoc{"conversation_id": "gone", "start": listNow, "end": listNow.Add(time.Second)}}})
	for _, erased := range []bool{false, true} {
		f.seed("deleted_conversations/gone", mcpDoc{"erases_voice_samples": erased})
		err := f.bench.Store.ReadTenant(t.Context(), apitest.CallForTest(t, ownerID), func(tx docstore.TenantReadTx) error {
			cards := disclosure.New(tx, ownerID)
			view, _, err := cards.Project(card)
			audio := cards.OrdinaryAudio(card)
			if erased && (view != nil || len(audio) != 0 || !errors.Is(err, disclosure.ErrUnread)) {
				t.Fatalf("unverified copy: %v %v %v", view, audio, err)
			}
			if !erased && (err != nil || len(audio) != 1) {
				t.Fatalf("unrelated marker: %v %v", audio, err)
			}
			return nil
		})
		if err != nil {
			t.Fatal(err)
		}
	}
}

func TestMixedHomeRefillsHiddenPage(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	at := listNow.Add(-time.Hour)
	card, rec := mergedPair(at, "hidden-note")
	f.capture("hidden-note", at, card)
	f.capture("src-hidden-note", at, rec)
	f.seed("deleted_conversations/src-hidden-note", mcpDoc{"id": "src-hidden-note"})
	for i, id := range []string{"older", "oldest"} {
		f.capture(id, at.Add(-time.Duration(i+1)*time.Hour), mcpDoc{"status": "completed"})
	}
	const query = "statuses=completed&limit=1&offset=0"
	first := f.poll(query)
	token := first.Header().Get("X-Omi-Next-Cursor")
	if first.Code != 200 || token == "" || !strings.Contains(first.Body.String(), `"id":"older"`) {
		t.Fatalf("first %d cursor %q: %.360s", first.Code, token, first.Body.String())
	}
	second := f.poll(query + "&cursor=" + token)
	if second.Code != 200 || !strings.Contains(second.Body.String(), `"id":"oldest"`) {
		t.Fatalf("next %d: %.360s", second.Code, second.Body.String())
	}
}

type mixedRecordingObject struct{}

func (mixedRecordingObject) Exists(context.Context, string, string) (bool, error) { return true, nil }

func TestMixedRecordingStoredForms(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.store.WithMedia(nil, mixedRecordingObject{})
	call := apitest.CallForTest(t, ownerID)
	for _, form := range []string{"multipart", "enhanced"} {
		card, rec := mergedPair(listNow, form)
		if form == "enhanced" {
			data, err := json.Marshal(card["transcript_segments"])
			if err != nil {
				t.Fatal(err)
			}
			sealed, err := f.store.codec.Seal(ownerID, data)
			if err != nil {
				t.Fatal(err)
			}
			card["data_protection_level"], card["transcript_segments"] = "enhanced", sealed
		} else {
			part := multipartBlob(t, "first")
			key := fmt.Sprintf("%x", sha256.Sum256(part))
			f.seed("conversations/"+form+"/transcript_parts/"+key, mcpDoc{"blob": part})
			card["data_protection_level"] = "standard"
			card["transcript_segments"] = mcpDoc{"format": multipartFormat, "conversation_id": form, "parts": []any{key}, "tail": multipartBlob(t, "tail")}
		}
		f.capture(form, listNow, card)
		f.capture("src-"+form, listNow, rec)
		if ok, err := f.store.Recording(t.Context(), call, form); err != nil || !ok {
			t.Fatalf("%s: %t %v", form, ok, err)
		}
		f.seed("deleted_conversations/plain-"+form, mcpDoc{"id": "plain-" + form})
		if ok, err := f.store.Recording(t.Context(), call, form); !errors.Is(err, ErrMissing) || ok {
			t.Fatalf("%s cut: %t %v", form, ok, err)
		}
	}
}

func TestMixedMalformedEnhancedDetail(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	card, rec := mergedPair(listNow, "damaged")
	card["data_protection_level"], card["transcript_segments"] = "enhanced", "bad"
	f.capture("damaged", listNow, card)
	f.capture("src-damaged", listNow, rec)
	detail, err := f.store.ReadDetail(t.Context(), apitest.CallForTest(t, ownerID), "damaged", false)
	if err != nil || detail.ID != "damaged" || detail.Protection != "enhanced" || len(detail.Segments) != 0 || strings.Contains(fmt.Sprint(detail), "private summary") {
		t.Fatalf("unsafe metadata fallback: %v %v", detail, err)
	}
}
