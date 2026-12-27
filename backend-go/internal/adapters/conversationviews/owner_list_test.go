package conversationviews

import (
	"fmt"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func ownerListPair(at time.Time, id string) (mcpDoc, mcpDoc) {
	card, src := listCardPair(at, id)
	card["folder_id"], card["source"], card["has_photos"] = "work", "omi", false
	card["transcript_segments"] = []any{mcpDoc{"id": "s", "text": "line", "speaker": "SPEAKER_00", "is_user": true, "start": 0.0, "end": 4.0}}
	return card, src
}

func TestFolderMissingPartOffsets(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	for i := range 6 {
		id := fmt.Sprintf("c%d", i)
		card, src := ownerListPair(listNow.Add(-time.Duration(i+1)*time.Hour), id)
		if i == 0 {
			card["data_protection_level"] = "standard"
			card["transcript_segments"] = mcpDoc{"format": multipartFormat, "conversation_id": id,
				"parts": []any{strings.Repeat("a", 64)}, "tail": multipartBlob(t, "tail")}
		}
		seedDetail(t, f.bench, id, card)
		seedDetail(t, f.bench, "src-"+id, src)
	}
	call := apitest.CallForTest(t, ownerID)
	for i, want := range [][]string{{"c1"}, {"c2", "c3"}, {"c4", "c5"}} {
		views, err := f.store.InFolder(t.Context(), call, "work", folders.Page{Limit: 2, Offset: i * 2})
		var got []string
		for _, v := range views {
			got = append(got, mcpValue[string](folderObject(t, v)["id"]))
		}
		if err != nil || !slices.Equal(got, want) {
			t.Errorf("offset %d: got %v, %v, want %v", i*2, got, err, want)
		}
	}
}

func TestOwnerListsUndatedCapture(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	for i, id := range []string{"undated", "other"} {
		card, src := ownerListPair(listNow.Add(-time.Duration(i+1)*time.Hour), id)
		if i == 0 {
			src["capture_time_trust"] = "untrusted"
		}
		seedDetail(t, f.bench, id, card)
		seedDetail(t, f.bench, "src-"+id, src)
	}
	call := apitest.CallForTest(t, ownerID)
	page, err := f.store.ListPage(t.Context(), call, conversations.Filter{Statuses: []string{"completed"}, Limit: 2})
	if err != nil || !strings.Contains(string(page.Body), `"id":"undated"`) || !strings.Contains(string(page.Body), `"id":"other"`) {
		t.Errorf("Home: %s, %v", page.Body, err)
	}
	views, err := f.store.InFolder(t.Context(), call, "work", folders.Page{Limit: 2})
	if err != nil || len(views) != 2 || folderObject(t, views[0])["id"] != "undated" || folderObject(t, views[1])["id"] != "other" {
		t.Errorf("folder: %d rows, %v", len(views), err)
	}
}
