package pagecursor

import (
	"errors"
	"fmt"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/conversationviews/readmodel/readmodeltest"
)

// The recorder's environment: the e2e ENCRYPTION_SECRET (backend/testing/e2e/conftest.py, a
// test value), the default TTL, and the clock every case was recorded at (given.clock).
var (
	recordedSecret = []byte("test-encryption-secret-for-e2e-testing-32chars!")
	recordedNow    = time.Date(2026, 12, 8, 12, 0, 0, 0, time.UTC)
)

// TestRecordedPythonTaps replays every pagecursor tap recorded from Python: minted tokens,
// decoded positions and scope strings must be byte-equal, and a Python ValueError is ErrInvalid.
func TestRecordedPythonTaps(t *testing.T) {
	taps := readmodeltest.Load(t, "testdata/goldens")
	codec := New(recordedSecret, 3600*time.Second)
	passed := 0
	for i, tap := range taps {
		name := fmt.Sprintf("%04d_%s_%s", i, tap.Case, tap.Oracle[strings.LastIndex(tap.Oracle, ":")+1:])
		if t.Run(name, func(t *testing.T) { checkCursorTap(t, codec, tap) }) {
			passed++
		}
	}
	t.Logf("pagecursor: %d of %d Python taps pass", passed, len(taps))
}

func checkCursorTap(t *testing.T, codec Codec, tap readmodeltest.Tap) {
	t.Helper()
	in := readmodeltest.Input(t, tap)
	switch tap.Oracle {
	case "utils.conversation_page_cursor:query_scope":
		params := as[map[string]any](in["parameters"])
		readmodeltest.Equal(t, tap, Scope(scopeDict(t, params)), readmodeltest.Return(t, tap))
	case "utils.conversation_page_cursor:encode_cursor":
		at := as[time.Time](in["timestamp"])
		id := as[string](in["document_id"])
		scope := as[string](in["scope"])
		got, err := codec.Encode(readmodel.Position{CreatedAt: at, ID: id}, scope, recordedNow)
		if err != nil {
			t.Fatalf("%s: Encode: %v", tap.Case, err)
		}
		readmodeltest.Equal(t, tap, got, readmodeltest.Return(t, tap))
	case "utils.conversation_page_cursor:decode_cursor":
		token := as[string](in["token"])
		scope := as[string](in["scope"])
		got, err := codec.Decode(token, scope, recordedNow)
		if tap.Error != "" {
			if !strings.HasPrefix(tap.Error, "ValueError") || !errors.Is(err, ErrInvalid) {
				t.Errorf("%s: Python raises %s; Go answers %v, %v", tap.Case, tap.Error, got, err)
			}
			return
		}
		if err != nil {
			t.Fatalf("%s: Decode: %v", tap.Case, err)
		}
		readmodeltest.Equal(t, tap, []any{got.CreatedAt, got.ID}, readmodeltest.Return(t, tap))
	default:
		t.Fatalf("unhandled oracle %s", tap.Oracle)
	}
}

// scopeDict is the recorded parameters dict as a ScopeDict: lists of str become []string, a
// naive datetime ({"$naive": ...}) becomes its str(), an aware one stays a time.Time.
func scopeDict(t *testing.T, params map[string]any) readmodel.ScopeDict {
	t.Helper()
	d := readmodel.ScopeDict{}
	for key, value := range params {
		switch v := value.(type) {
		case []any:
			items := make([]string, len(v))
			for i, item := range v {
				s, ok := item.(string)
				if !ok {
					t.Fatalf("scope %s[%d]: %T", key, i, item)
				}
				items[i] = s
			}
			d[key] = items
		case map[string]any:
			naive, ok := v["$naive"].(time.Time)
			if !ok || len(v) != 1 {
				t.Fatalf("scope %s: unhandled %#v", key, v)
			}
			d[key] = pyDatetime(naive, true)
		default:
			d[key] = v
		}
	}
	return d
}

// as is v as a T, or T's zero value when v is not one (an absent or null recorded value).
func as[T any](v any) T {
	x, ok := v.(T)
	if !ok {
		var zero T
		return zero
	}
	return x
}
