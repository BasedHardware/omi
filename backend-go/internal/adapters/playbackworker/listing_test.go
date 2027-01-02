package playbackworker

import (
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"net/http"
	"net/http/httptest"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"google.golang.org/api/option"
	gcs "google.golang.org/api/storage/v1"
)

// regionalStore serves versioned objects and counts requests by kind and root directory.
type regionalStore struct {
	live      map[string]archiveObject
	calls     map[string]int
	page      int
	failPage  int
	truncate  int
	hang      bool
	afterList func(prefix string)
	errs      []error
}

func (s *regionalStore) encode(w http.ResponseWriter, v any) {
	if err := json.NewEncoder(w).Encode(v); err != nil {
		s.errs = append(s.errs, err)
	}
}

func (s *regionalStore) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	_, path, _ := strings.Cut(r.URL.Path, "/b/")
	_, key, _ := strings.Cut(path, "/o")
	key = strings.TrimPrefix(key, "/")
	q := r.URL.Query()
	if key == "" {
		s.list(w, r)
		return
	}
	kind := "metadata"
	if q.Get("alt") == "media" {
		kind = "payload"
	}
	root, _, _ := strings.Cut(key, "/")
	s.calls[kind+":"+root]++
	row, ok := s.live[key]
	if !ok {
		w.WriteHeader(http.StatusNotFound)
		return
	}
	pinned, meta := q.Get("ifGenerationMatch"), q.Get("ifMetagenerationMatch")
	if pinned != "" && pinned != strconv.FormatInt(row.object.Generation, 10) || meta != "" && meta != strconv.FormatInt(row.object.Metageneration, 10) {
		w.WriteHeader(http.StatusPreconditionFailed)
		return
	}
	if kind == "payload" {
		if _, err := w.Write(row.data); err != nil {
			s.errs = append(s.errs, err)
		}
		return
	}
	s.encode(w, row.object)
}

func (s *regionalStore) list(w http.ResponseWriter, r *http.Request) {
	q := r.URL.Query()
	prefix := q.Get("prefix")
	root, _, _ := strings.Cut(prefix, "/")
	s.calls["list:"+root]++
	if s.hang {
		<-r.Context().Done()
		return
	}
	start := 0
	if token := q.Get("pageToken"); token != "" {
		var err error
		if start, err = strconv.Atoi(token); err != nil {
			s.errs = append(s.errs, err)
		}
	}
	if s.failPage > 0 && start/s.page == s.failPage-1 {
		w.WriteHeader(http.StatusForbidden)
		return
	}
	names := slices.DeleteFunc(slices.Sorted(maps.Keys(s.live)), func(name string) bool { return !strings.HasPrefix(name, prefix) })
	end := min(start+s.page, len(names))
	var out gcs.Objects
	if end < len(names) && s.truncate == 0 {
		out.NextPageToken = strconv.Itoa(end)
	}
	if s.truncate > 0 {
		end = min(end, s.truncate)
	}
	for _, name := range names[start:end] {
		out.Items = append(out.Items, s.live[name].object)
	}
	s.encode(w, &out)
	if s.afterList != nil {
		s.afterList(prefix)
	}
}

// regionalFixture stores count published packs, framed and unframed in turn.
func regionalFixture(t *testing.T, count int) (*regionalStore, Chunks, []receipt) {
	t.Helper()
	store := &regionalStore{live: map[string]archiveObject{}, calls: map[string]int{}, page: 1000}
	var routes []receipt
	for i := range count {
		raw, m, r := packFixture(t, "regional", i%2 == 0)
		r.Path, r.Manifest = fmt.Sprintf("raw-live/u/r/%04d/a.bin", i), fmt.Sprintf("audio-outbox/u/r/%04d/m.bin", i)
		raw.object.Name, m.object.Name = r.Path, r.Manifest
		raw.object.Metageneration, m.object.Metageneration = 3, 3
		raw.object.TimeCreated = "2026-12-01T00:00:00Z"
		var body doc
		if err := json.Unmarshal(m.data, &body); err != nil {
			t.Fatal(err)
		}
		body["media"] = r.mediaRef
		data, err := json.Marshal(body)
		if err != nil {
			t.Fatal(err)
		}
		m.data, m.object.Size, r.Digest = data, uint64(len(data)), checksum(data)
		m.object.Metadata["sha256"] = r.Digest
		store.live[r.Path], store.live[r.Manifest] = raw, m
		routes = append(routes, r)
	}
	server := httptest.NewServer(store)
	t.Cleanup(server.Close)
	client, err := gcs.NewService(t.Context(), option.WithEndpoint(server.URL+"/"), option.WithHTTPClient(server.Client()))
	if err != nil {
		t.Fatal(err)
	}
	return store, Chunks{Objects: client.Objects, Regional: "regional"}, routes
}

func regionalRead(t *testing.T, store *regionalStore, s Chunks, routes []receipt, joined bool) ([]chunk, error) {
	t.Helper()
	clear(store.calls)
	s.ListRegional = joined
	parts, err := s.regionalPacks(t.Context(), "u", "r", routes, nil)
	if failed := errors.Join(store.errs...); failed != nil {
		t.Fatal(failed)
	}
	return parts, err
}

// written renders every fact an inventory entry carries, including its object.
func written(t *testing.T, parts []chunk) []string {
	t.Helper()
	var out []string
	for _, c := range parts {
		data, err := json.Marshal([]any{c.obj, c.bucket, c.stamp, c.legacy, c.span, c.raw, c.offset, c.count, c.expected, c.until, c.frames})
		if err != nil {
			t.Fatal(err)
		}
		out = append(out, string(data))
	}
	return out
}

// sameInventory requires one answer, or one error, from both switch settings.
func sameInventory(t *testing.T, store *regionalStore, s Chunks, routes []receipt) ([]chunk, error) {
	t.Helper()
	before, want := regionalRead(t, store, s, routes, false)
	if store.calls["list:raw-live"]+store.calls["list:audio-outbox"] != 0 {
		t.Fatal("the disabled switch listed the regional bucket")
	}
	after, err := regionalRead(t, store, s, routes, true)
	if !slices.Equal(written(t, after), written(t, before)) || (err == nil) != (want == nil) || want != nil && err.Error() != want.Error() {
		t.Fatalf("inventory differs: %d parts, %v; want %d parts, %v", len(after), err, len(before), want)
	}
	return after, err
}

func TestRegionalListingCalls(t *testing.T) {
	for _, tc := range []struct{ count, lists, gets int }{{1, 0, 1}, {12, 0, 12}, {13, 1, 0}, {200, 1, 0}} {
		store, s, routes := regionalFixture(t, tc.count)
		parts, err := sameInventory(t, store, s, routes)
		if err != nil || len(parts) != 2*tc.count {
			t.Fatal(len(parts), err)
		}
		for _, root := range []string{"raw-live", "audio-outbox"} {
			if store.calls["list:"+root] != tc.lists || store.calls["metadata:"+root] != tc.gets {
				t.Fatalf("%d packs: %v", tc.count, store.calls)
			}
		}
		if store.calls["payload:audio-outbox"] != tc.count {
			t.Fatalf("%d packs: %v", tc.count, store.calls)
		}
	}
}

func TestRegionalListingInexactObject(t *testing.T) {
	faults := map[string]func(*regionalStore, string){
		"missing": func(s *regionalStore, name string) { delete(s.live, name) },
		"generation": func(s *regionalStore, name string) {
			s.live[name].object.Generation++
		},
		"hash": func(s *regionalStore, name string) { s.live[name].object.Metadata["sha256"] = "bad" },
	}
	for fault, apply := range faults {
		for _, manifest := range []bool{false, true} {
			t.Run(fmt.Sprint(fault, manifest), func(t *testing.T) {
				store, s, routes := regionalFixture(t, 20)
				name, root := routes[7].Path, "raw-live"
				if manifest {
					name, root = routes[7].Manifest, "audio-outbox"
				}
				apply(store, name)
				if _, err := sameInventory(t, store, s, routes); err == nil {
					t.Fatal("accepted an inexact object")
				}
				if store.calls["metadata:"+root] != 1 {
					t.Fatalf("object was not read individually: %v", store.calls)
				}
			})
		}
	}
}

func TestRegionalListingUnpublished(t *testing.T) {
	store, s, routes := regionalFixture(t, 21)
	parts, err := sameInventory(t, store, s, routes[:20])
	if err != nil || len(parts) != 40 || slices.ContainsFunc(parts, func(c chunk) bool { return c.obj.Name == routes[20].Path }) {
		t.Fatal("listing published an object without a receipt", len(parts), err)
	}
}

func lookupCount(t *testing.T, reg *prometheus.Registry, kind, result string) int {
	t.Helper()
	families, err := reg.Gather()
	if err != nil {
		t.Fatal(err)
	}
	for _, family := range families {
		for _, m := range family.GetMetric() {
			// Labels are gathered in name order: object, then result.
			if labels := m.GetLabel(); labels[0].GetValue() == kind && labels[1].GetValue() == result {
				return int(m.GetCounter().GetValue())
			}
		}
	}
	return 0
}

func TestRegionalListingPages(t *testing.T) {
	for _, tc := range []struct {
		name                     string
		page, failPage, truncate int
		lists, gets              int
	}{
		{"every page", 7, 0, 0, 3, 0}, {"truncated", 1000, 0, 15, 1, 5}, {"first page fails", 10, 1, 0, 1, 20}, {"later page fails", 10, 2, 0, 2, 20},
	} {
		t.Run(tc.name, func(t *testing.T) {
			store, s, routes := regionalFixture(t, 20)
			reg := prometheus.NewRegistry()
			lookups, err := NewLookups(reg)
			if err != nil {
				t.Fatal(err)
			}
			s.Lookups, store.page, store.failPage, store.truncate = lookups, tc.page, tc.failPage, tc.truncate
			parts, err := sameInventory(t, store, s, routes)
			if err != nil || len(parts) != 40 {
				t.Fatal(len(parts), err)
			}
			for kind, root := range map[string]string{"media": "raw-live", "manifest": "audio-outbox"} {
				if store.calls["list:"+root] != tc.lists || store.calls["metadata:"+root] != tc.gets {
					t.Fatal(store.calls)
				}
				failed := 0
				if tc.failPage > 0 {
					failed = 1
				}
				for result, want := range map[string]int{"list": 1, "failed": failed, "unmatched": tc.gets, "matched": 20 - tc.gets} {
					if got := lookupCount(t, reg, kind, result); got != want {
						t.Errorf("%s %s: got %d want %d", kind, result, got, want)
					}
				}
			}
		})
	}
}

func TestRegionalListingStaysBoundedWhenStreaming(t *testing.T) {
	store, s, routes := regionalFixture(t, 20)
	store.page, s.streaming = 1, true // Twenty pages pass the bound that other streaming listings lift.
	parts, err := sameInventory(t, store, s, routes)
	if err != nil || len(parts) != 40 || store.calls["list:raw-live"] != 12 || store.calls["metadata:raw-live"] != 20 {
		t.Fatal(len(parts), err, store.calls)
	}
}

func TestRegionalListingStalled(t *testing.T) {
	store, s, routes := regionalFixture(t, 1)
	store.hang = true
	stalled := s.regionalListing("media", "raw-live/u/r/")
	if stalled.budget != listBudget {
		t.Fatal("listing has no time bound")
	}
	stalled.budget = 20 * time.Millisecond
	parts, err := s.regionalPack(t.Context(), "u", "r", routes[0], stalled, nil)
	if err != nil || len(parts) != 2 || store.calls["list:raw-live"] != 1 || store.calls["metadata:raw-live"] != 1 {
		t.Fatal(len(parts), err, store.calls)
	}
}

func TestRegionalListingStaleManifest(t *testing.T) {
	store, s, routes := regionalFixture(t, 20)
	store.afterList = func(prefix string) {
		if strings.HasPrefix(prefix, "audio-outbox/") {
			store.live[routes[3].Manifest].object.Metageneration++
		}
	}
	parts, err := regionalRead(t, store, s, routes, true)
	if err != nil || len(parts) != 40 || store.calls["metadata:audio-outbox"] != 1 {
		t.Fatal(len(parts), err, store.calls)
	}
	store.afterList = func(string) { delete(store.live, routes[3].Manifest) }
	if _, err = regionalRead(t, store, s, routes, true); err == nil || errors.Is(err, ErrChanged) || !status(err, http.StatusNotFound) {
		t.Fatal("a removed manifest must keep its own answer", err)
	}
}
