package conversationviews

import (
	"net/http"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/conversations"
)

// shapeReasons are the reasons conversations.ShapeReason can name: the refusals decided before
// any row is read. Any other counted reason is a stored row's.
func shapeReasons() []string {
	return []string{
		conversations.ReasonQueryInvalid, conversations.ReasonDateOffset, conversations.ReasonCursorPartial,
		conversations.ReasonCompactRows, conversations.ReasonUnsupportedShape, conversations.ReasonCutoffMissing,
		conversations.ReasonPendingAudioCard,
	}
}

// checkShape holds conversations.ShapeReason to what the route did with req (status, and the
// counter series it moved), under the levers serveCase configures (none set):
//   - a reason decided by shape alone answers 503 and, on the list, counts that reason;
//   - "" counts no shape reason;
//   - cutoff_missing, pending_audio_card and a list offset may answer or count only themselves.
func checkShape(t *testing.T, id string, req *http.Request, status int, counted map[string]float64) {
	t.Helper()
	want := conversations.ShapeReason(req.URL.Path, req.URL.Query(), req.Header.Get, conversations.ShapeLevers{})
	list := req.URL.Path == "/v1/conversations"
	var got []string
	for key, value := range counted {
		parts := strings.Split(key, "/") // name/route/reason
		if value > 0 && len(parts) == 3 && slices.Contains(shapeReasons(), parts[2]) {
			got = append(got, parts[2])
		}
	}
	owner := want == conversations.ReasonCutoffMissing || want == conversations.ReasonPendingAudioCard ||
		(list && want == conversations.ReasonUnsupportedShape)
	switch {
	case want == "":
		if len(got) > 0 {
			t.Errorf("%s: ShapeReason serves on shape, the route counted %v", id, got)
		}
	case owner:
		if len(got) > 1 || (len(got) == 1 && got[0] != want) {
			t.Errorf("%s: ShapeReason %s, the route counted %v", id, want, got)
		}
	default:
		if status != http.StatusServiceUnavailable || (list && !slices.Equal(got, []string{want})) {
			t.Errorf("%s: ShapeReason %s, the route answered %d counting %v", id, want, status, got)
		}
	}
}
