package conversationviews

import (
	"fmt"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
	"github.com/BasedHardware/omi/backend-go/internal/api/folders"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apitest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

func TestOwnerListIntervals(t *testing.T) {
	f := newListFixture(t, clock.Fixed{T: listNow}, nil)
	f.cutCard()
	call := apitest.CallForTest(t, ownerID)
	page, err := f.store.ListPage(t.Context(), call, conversations.Filter{Statuses: []string{"completed"}, Limit: 2})
	if err != nil {
		t.Fatal(err)
	}
	views, err := f.store.InFolder(t.Context(), call, "work", folders.Page{Limit: 2})
	if err != nil || len(views) != 1 {
		t.Fatalf("folder: %d rows, %v", len(views), err)
	}
	for name, body := range map[string]string{"list": string(page.Body), "folder": fmt.Sprint(folderObject(t, views[0]))} {
		if !strings.Contains(body, "kept first") || !strings.Contains(body, "kept last") ||
			strings.Contains(body, "deleted middle") || strings.Contains(body, "Synthetic title") || strings.Contains(body, "Synthetic overview") {
			t.Errorf("%s: unexpected interval view", name)
		}
	}
}
