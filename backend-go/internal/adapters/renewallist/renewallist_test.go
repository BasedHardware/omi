package renewallist

import (
	"encoding/base64"
	"encoding/hex"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"slices"
	"strings"
	"testing"
	"time"

	"google.golang.org/api/option"
	"google.golang.org/api/secretmanager/v1"
)

const testKey = "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f"

var madeAt = time.Date(2026, 12, 26, 6, 0, 0, 0, time.UTC)

func entry(t *testing.T, uid string) string {
	t.Helper()
	return base64.RawURLEncoding.EncodeToString(digest(rawKey(t), entryScope+uid)[:entryBytes])
}

func rawKey(t *testing.T) []byte {
	t.Helper()
	key, err := hex.DecodeString(testKey)
	if err != nil {
		t.Fatal(err)
	}
	return key
}

func sealed(t *testing.T, text string) []byte {
	t.Helper()
	return []byte(text + hex.EncodeToString(digest(rawKey(t), text)) + "\n")
}

func listOf(t *testing.T, uids ...string) string {
	t.Helper()
	entries := make([]string, len(uids))
	for i, uid := range uids {
		entries[i] = entry(t, uid)
	}
	slices.Sort(entries)
	return fmt.Sprintf(`{"version":1,"made_at":"2026-12-26T06:00:00Z","entries":%d}`, len(uids)) + "\n" + strings.Join(entries, "\n") + "\n"
}

func TestParseNamesOnlyTheListed(t *testing.T) {
	list, err := Parse([]byte(testKey+"\n"), sealed(t, listOf(t, "a", "b", "c")), 3, madeAt.Add(time.Hour))
	if err != nil || list.Entries() != 3 || !list.MadeAt.Equal(madeAt) || len(list.Check) != 8 {
		t.Fatalf("%+v %v", list, err)
	}
	for uid, want := range map[string]bool{"a": true, "b": true, "c": true, "d": false, "": false} {
		if list.Excludes(uid) != want {
			t.Errorf("%q excluded = %t", uid, !want)
		}
	}
	if !(List{}).Excludes("anybody") {
		t.Error("without a list somebody is renewed")
	}
}

// The publisher computes the same bytes. Its own test holds this vector too.
func TestParseReadsThePublishedVector(t *testing.T) {
	const vector = `{"version":1,"made_at":"2026-12-26T06:00:00Z","entries":2}` + "\nYtG3hBFF0Y-gbl_Oj39e3g\nnfcatxBS4Q7CVngzfZUOGQ\n23ef41b1813365ef9c30f1ea12dbb44ab71ef6dbc649021529fcaf99270e2040\n"
	list, err := Parse([]byte(testKey), []byte(vector), 2, madeAt)
	if err != nil || !list.Excludes("person-one") || !list.Excludes("person-two") || list.Excludes("person-three") {
		t.Fatalf("%+v %v", list, err)
	}
}

func TestParseRefusesADoubtfulList(t *testing.T) {
	whole := listOf(t, "a", "b", "c")
	lines := strings.SplitAfter(whole, "\n")
	for name, tc := range map[string]struct {
		key     string
		payload []byte
		now     time.Time
		want    error
	}{
		"empty":                {testKey, nil, madeAt, ErrSeal},
		"another key":          {strings.Repeat("ab", 32), sealed(t, whole), madeAt, ErrSeal},
		"a short key":          {testKey[:62], sealed(t, whole), madeAt, ErrKey},
		"no key":               {"", sealed(t, whole), madeAt, ErrKey},
		"no seal":              {testKey, []byte(whole), madeAt, ErrSeal},
		"an entry was cut":     {testKey, []byte(strings.Replace(string(sealed(t, whole)), lines[2], "", 1)), madeAt, ErrSeal},
		"a wrong count":        {testKey, sealed(t, lines[0]+lines[1]+lines[2]), madeAt, ErrFormat},
		"an entry twice":       {testKey, sealed(t, lines[0]+lines[1]+lines[2]+lines[2]), madeAt, ErrFormat},
		"out of order":         {testKey, sealed(t, lines[0]+lines[2]+lines[1]+lines[3]), madeAt, ErrFormat},
		"an entry that is not": {testKey, sealed(t, lines[0]+lines[1]+lines[2]+"zzzz\n"), madeAt, ErrFormat},
		"another version":      {testKey, sealed(t, strings.Replace(whole, `"version":1`, `"version":2`, 1)), madeAt, ErrFormat},
		"no header":            {testKey, sealed(t, lines[1]), madeAt, ErrFormat},
		"nobody":               {testKey, sealed(t, `{"version":1,"made_at":"2026-12-26T06:00:00Z","entries":0}`+"\n"), madeAt, ErrShort},
		"too few":              {testKey, sealed(t, listOf(t, "a", "b")), madeAt, ErrShort},
		"too old":              {testKey, sealed(t, whole), madeAt.Add(MaxAge + time.Second), ErrStale},
		"from the future":      {testKey, sealed(t, whole), madeAt.Add(-time.Hour), ErrStale},
		"no date":              {testKey, sealed(t, strings.Replace(whole, `"made_at":"2026-12-26T06:00:00Z",`, "", 1)), madeAt, ErrStale},
	} {
		t.Run(name, func(t *testing.T) {
			if _, err := Parse([]byte(tc.key), tc.payload, 3, tc.now); !errors.Is(err, tc.want) {
				t.Fatalf("got %v, want %v", err, tc.want)
			}
		})
	}
}

func TestSecretsReadsOnlyTheLatestVersion(t *testing.T) {
	for name, tc := range map[string]struct {
		status int
		body   string
		want   string
	}{
		"ok":       {http.StatusOK, `{"payload":{"data":"bGlzdA=="}}`, "list"},
		"disabled": {http.StatusBadRequest, `{}`, ""},
		"missing":  {http.StatusNotFound, `{}`, ""},
		"empty":    {http.StatusOK, `{}`, ""},
	} {
		t.Run(name, func(t *testing.T) {
			var asked string
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				asked = r.URL.Path
				w.Header().Set("Content-Type", "application/json")
				w.WriteHeader(tc.status)
				if _, err := w.Write([]byte(tc.body)); err != nil {
					t.Error(err)
				}
			}))
			defer server.Close()
			service, err := secretmanager.NewService(t.Context(), option.WithEndpoint(server.URL), option.WithoutAuthentication())
			if err != nil {
				t.Fatal(err)
			}
			got, err := Secrets{Service: service}.Read(t.Context(), "projects/p/secrets/s")
			if string(got) != tc.want || (tc.want == "") != errors.Is(err, ErrUnavailable) || asked != "/v1/projects/p/secrets/s/versions/latest:access" {
				t.Fatalf("%q %v from %q", got, err, asked)
			}
		})
	}
}
