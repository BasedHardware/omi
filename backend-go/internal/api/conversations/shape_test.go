package conversations

import (
	"net/http"
	"net/url"
	"testing"
)

// ShapeReason on every shape the routes decide before a read, through decodeList,
// decodeDetail and ListRefusal. The handler-level agreement on every recorded case is
// conversationviews' checkShape, run by each corpus replay.
func TestShapeReason(t *testing.T) {
	t.Parallel()
	phone := http.Header{"X-App-Platform": {" iOS "}}
	for _, tc := range []struct {
		path, query string
		header      http.Header
		levers      ShapeLevers
		want        string
	}{
		// The capture poll and the default Home from the desktop app: served on shape.
		{"/v1/conversations", "statuses=in_progress&limit=1", nil, ShapeLevers{}, ""},
		{"/v1/conversations", "statuses=in_progress&limit=1&offset=0&unknown=x", phone, ShapeLevers{}, ""},
		{"/v1/conversations", "", http.Header{"X-App-Platform": {"macos"}}, ShapeLevers{}, ""},
		{"/v1/conversations", "cursor=abc", phone, ShapeLevers{}, ""},
		// Python's 400s are Go's too.
		{"/v1/conversations", "start_date=2026-12-09T00:00:00Z&end_date=2026-12-08T00:00:00Z", nil, ShapeLevers{}, ""},
		// decodeList's reasons, the levers, and the offset page.
		{"/v1/conversations", "limit=0", nil, ShapeLevers{}, ReasonQueryInvalid},
		{"/v1/conversations", "limit=1&limit=x", nil, ShapeLevers{}, ReasonQueryInvalid},
		{"/v1/conversations", "offset=-1", nil, ShapeLevers{}, ReasonQueryInvalid},
		{"/v1/conversations", "start_date=2026-12-05T00:00:00%2B05:30", nil, ShapeLevers{}, ReasonDateOffset},
		{"/v1/conversations", "statuses=in_progress", nil, ShapeLevers{CursorPartial: true}, ReasonCursorPartial},
		{"/v1/conversations", "", http.Header{"X-Omi-Home-List-Transcript": {"1"}}, ShapeLevers{IndexedListReads: true}, ReasonCompactRows},
		{"/v1/conversations", "", http.Header{"X-Omi-Home-List-Transcript": {"1"}}, ShapeLevers{}, ""},
		{"/v1/conversations", "statuses=completed", http.Header{"X-Omi-Home-List-Transcript": {"1"}}, ShapeLevers{IndexedListReads: true}, ReasonCompactRows},
		{"/v1/conversations", "statuses=in_progress,completed", http.Header{"X-Omi-Home-List-Transcript": {"1"}}, ShapeLevers{IndexedListReads: true}, ReasonCompactRows},
		// The capture poll can carry no list evidence: served under the flag (P1).
		{"/v1/conversations", "statuses=in_progress&limit=1&offset=0", http.Header{"X-Omi-Home-List-Transcript": {"1"}}, ShapeLevers{IndexedListReads: true}, ""},
		{"/v1/conversations", "statuses=in_progress&limit=1&offset=1", nil, ShapeLevers{}, ReasonUnsupportedShape},
		{"/v1/conversations", "offset=00", nil, ShapeLevers{}, ""},
		// The owner-dependent Home refusals: a negotiated first page or indexed cursor page, and
		// the phone app's first page.
		{"/v1/conversations", "", http.Header{"X-Omi-Home-Page-Mode": {"auto"}}, ShapeLevers{}, ReasonCutoffMissing},
		{"/v1/conversations", "cursor=abc", http.Header{"X-Omi-Home-Page-Mode": {"indexed"}}, ShapeLevers{}, ReasonCutoffMissing},
		{"/v1/conversations", "cursor=abc", http.Header{"X-Omi-Home-Page-Mode": {"auto"}}, ShapeLevers{}, ""},
		{"/v1/conversations", "", http.Header{"X-Omi-Home-Page-Mode": {"Auto"}}, ShapeLevers{}, ""},
		{"/v1/conversations", "", phone, ShapeLevers{}, ReasonPendingAudioCard},
		{"/v1/conversations", "starred=true", phone, ShapeLevers{}, ""},
		{"/v1/conversations", "start_date=2026-12-05T00:00:00Z", phone, ShapeLevers{}, ""},
		// Detail: the status poll only.
		{"/v1/conversations/c1", "status_poll=1", nil, ShapeLevers{}, ""},
		{"/v1/conversations/c1", "status_poll=1&include_discarded=maybe", nil, ShapeLevers{}, ""},
		{"/v1/conversations/c1", "", nil, ShapeLevers{}, ""},
		{"/v1/conversations/c1", "include_discarded=true&source=omi", nil, ShapeLevers{}, ""},
		{"/v1/conversations/c1", "", http.Header{"X-Omi-Recording-Detail": {"0"}}, ShapeLevers{}, ""},
		{"/v1/conversations/c1", "", http.Header{"X-Omi-Recording-Detail": {"1"}}, ShapeLevers{}, ReasonUnsupportedShape},
		{"/v1/conversations/c1", "status_poll=1", http.Header{"X-Omi-Recording-Detail": {"1"}}, ShapeLevers{}, ""},
		{"/v1/conversations/c1", "status_poll=0", nil, ShapeLevers{}, ReasonUnsupportedShape},
		{"/v1/conversations/c1", "include_translations=true", nil, ShapeLevers{}, ReasonUnsupportedShape},
		{"/v1/conversations/c1", "translation_cursor=x", nil, ShapeLevers{}, ReasonUnsupportedShape},
		{"/v1/conversations/c1", "status_poll=1&status_poll=1", nil, ShapeLevers{}, ReasonUnsupportedShape},
		{"/v1/conversations/c1", "status_poll=1&include_translations=false", nil, ShapeLevers{}, ReasonUnsupportedShape},
		// Paths these routes do not serve.
		{"/v1/conversations/count", "", nil, ShapeLevers{}, ReasonNotRead},
		{"/v1/conversations/live", "", nil, ShapeLevers{}, ReasonNotRead},
		{"/v1/conversations/c1/photos", "", nil, ShapeLevers{}, ReasonNotRead},
		{"/v2/conversations", "", nil, ShapeLevers{}, ReasonNotRead},
	} {
		query, err := url.ParseQuery(tc.query)
		if err != nil {
			t.Fatal(err)
		}
		if tc.header == nil {
			tc.header = http.Header{}
		}
		if got := ShapeReason(tc.path, query, tc.header.Get, tc.levers); got != tc.want {
			t.Errorf("%s?%s %v %+v: %q, want %q", tc.path, tc.query, tc.header, tc.levers, got, tc.want)
		}
	}
}
