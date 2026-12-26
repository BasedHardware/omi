package updates_test

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"os"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates"
	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix/apixtest"
	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
)

var now = time.Date(2026, 12, 10, 21, 0, 0, 0, time.UTC)

// world is everything outside the unit, as the ports see it. It holds values and counts
// calls; it decides nothing.
type world struct {
	updates.Registry
	lists   map[updates.Feed][]rules.Release
	listErr error
	loads   map[updates.Feed]int

	pointers map[rules.Channel]updates.PointerLookup
	resolves int

	previews   map[string]rules.PreviewManifest
	previewErr error
	previewAsk []string

	policyDoc    map[string]any
	policyExists bool
	policyErr    error
	notice       *rules.Notice

	mode updates.PointerMode

	bridge       rules.SparkleBridge
	byTag        map[string]rules.Release
	bridgeMisses []string
}

func (w *world) Load(_ context.Context, call apix.Call, feed updates.Feed) (updates.ReleaseList, error) {
	if w.loads == nil {
		w.loads = make(map[updates.Feed]int)
	}
	w.loads[feed]++
	if err := call.Err(); err != nil {
		return updates.ReleaseList{}, err
	}
	if w.listErr != nil {
		return updates.ReleaseList{}, w.listErr
	}
	source := rules.ListFresh
	if len(w.lists[feed]) == 0 {
		source = rules.ListEmpty
	}
	return updates.ReleaseList{Releases: w.lists[feed], Source: source}, nil
}

func (w *world) ByTag(_ context.Context, _ apix.Call, tag string) (rules.Release, bool) {
	release, ok := w.byTag[tag]
	return release, ok
}

func (w *world) Resolve(_ context.Context, _ apix.Call, channel rules.Channel) updates.PointerLookup {
	w.resolves++
	if lookup, ok := w.pointers[channel]; ok {
		return lookup
	}
	return updates.PointerLookup{Miss: rules.MissAbsent}
}

func (w *world) Current(_ context.Context, _ apix.Call, slug string) (rules.PreviewManifest, bool, error) {
	w.previewAsk = append(w.previewAsk, slug)
	m, ok := w.previews[slug]
	return m, ok, w.previewErr
}

func (w *world) Immutable(_ context.Context, _ apix.Call, slug, sourceSHA string) (rules.PreviewManifest, bool, error) {
	w.previewAsk = append(w.previewAsk, slug+"/"+sourceSHA)
	m, ok := w.previews[slug+"/"+sourceSHA]
	return m, ok, w.previewErr
}

func (w *world) Document(context.Context, apix.Call) (map[string]any, bool, error) {
	return w.policyDoc, w.policyExists, w.policyErr
}

func (w *world) notices() noticePort { return noticePort{w} }

type noticePort struct{ w *world }

func (n noticePort) Current(context.Context, apix.Call) *rules.Notice { return n.w.notice }

func (w *world) unit(t *testing.T) apix.Unit {
	t.Helper()
	mode := w.mode
	if mode == 0 {
		mode = updates.PointersPrimary
	}
	unit, err := updates.Unit(updates.Ports{
		Registry: w, Releases: w, Pointers: w, Previews: w, Policies: w, Notices: w.notices(), Clock: clock.Fixed{T: now}, Mode: mode,
		Bridge: w.bridge, BridgeMissed: func(tag string) { w.bridgeMisses = append(w.bridgeMisses, tag) },
	})
	if err != nil {
		t.Fatal(err)
	}
	return unit
}

// request is one request to the unit.
type request struct {
	method, pattern string
	query           map[string][]string
	header          map[string]string
	path            map[string]string
	// uid is the account the shell authenticated; "" for an anonymous request.
	uid string
}

func get(pattern string, params ...string) request {
	r := request{method: "GET", pattern: pattern, query: map[string][]string{}}
	for i := 0; i+1 < len(params); i += 2 {
		r.query[params[i]] = append(r.query[params[i]], params[i+1])
	}
	return r
}

// response is what the shell would send.
type response struct {
	status int
	reason apix.Reason
	// detail is an error's detail when it is text; issues holds a validation list.
	detail string
	issues []issue
	body   any
	text   string
	header map[string]string
	// err is an error the handler did not classify: the shell's to map.
	err error
}

type issue struct {
	Type  string `json:"type"`
	Loc   []any  `json:"loc"`
	Input any    `json:"input"`
}

type buffer struct{ bytes.Buffer }

func (*buffer) Flush() error { return nil }

func (w *world) serve(t *testing.T, r request) response {
	t.Helper()
	return serveOn(context.Background(), t, w.unit(t), r)
}

func serveOn(ctx context.Context, t *testing.T, unit apix.Unit, r request) response {
	t.Helper()
	for _, route := range unit.Routes {
		if route.Method != r.method || route.Pattern != r.pattern {
			continue
		}
		call := apixtest.NewCall(t.Context(), t, apixtest.Spec{
			Principal: apix.Principal{Class: apix.AuthNone}, AudienceUID: r.uid,
			Unit: unit.Name, Method: r.method, Pattern: r.pattern,
		})
		allowed := map[string]bool{}
		for _, name := range route.Policy.Headers {
			allowed[name] = true
		}
		in := apix.Input{
			Path:  func(name string) string { return r.path[name] },
			Query: func(name string) []string { return r.query[name] },
			Header: func(name string) string {
				if !allowed[name] {
					return ""
				}
				return r.header[name]
			},
		}
		out, err := route.Handle(ctx, call, in)
		return respond(ctx, t, out, err)
	}
	t.Fatalf("no route %s %s", r.method, r.pattern)
	return response{}
}

func respond(ctx context.Context, t *testing.T, out apix.Output, err error) response {
	t.Helper()
	if refused, ok := errors.AsType[*apix.Error](err); ok {
		got := response{status: refused.Status, reason: refused.Reason, header: refused.Header}
		if text, ok := refused.Detail.(string); ok {
			got.detail = text
			return got
		}
		got.body = map[string]any{"detail": refused.Detail}
		data, marshalErr := json.Marshal(refused.Detail)
		if marshalErr != nil {
			t.Fatal(marshalErr)
		}
		if unmarshalErr := json.Unmarshal(data, &got.issues); unmarshalErr != nil {
			t.Fatal(unmarshalErr)
		}
		return got
	}
	if err != nil {
		return response{err: err}
	}
	got := response{status: out.Status, reason: apix.ReasonOK, header: out.Header}
	if got.status == 0 {
		got.status = 200
	}
	if out.Stream != nil {
		var w buffer
		if streamErr := out.Stream(ctx, &w); streamErr != nil {
			t.Fatal(streamErr)
		}
		got.text = w.String()
		return got
	}
	got.body = plain(t, out.Body)
	return got
}

// plain turns a value into what its JSON decodes to, so two bodies compare by content.
func plain(t *testing.T, value any) any {
	t.Helper()
	data, err := json.Marshal(value)
	if err != nil {
		t.Fatal(err)
	}
	var out any
	if err := json.Unmarshal(data, &out); err != nil {
		t.Fatal(err)
	}
	return out
}

func sameJSON(t *testing.T, a, b any) bool {
	t.Helper()
	left, err := json.Marshal(plain(t, a))
	if err != nil {
		t.Fatal(err)
	}
	right, err := json.Marshal(plain(t, b))
	if err != nil {
		t.Fatal(err)
	}
	return bytes.Equal(left, right)
}

// feedLists is the release lists of a world: one feed holding releases, the other empty.
func feedLists(feed updates.Feed, releases []rules.Release) map[updates.Feed][]rules.Release {
	lists := make(map[updates.Feed][]rules.Release)
	lists[feed] = releases
	return lists
}

// The vectors are the Python routes' own answers (docs/ports/updates/vectors/gen_vectors.py).

type wireRelease struct {
	Tag         string `json:"tag_name"`
	Draft       bool   `json:"draft"`
	Prerelease  bool   `json:"prerelease"`
	PublishedAt string `json:"published_at"`
	Body        string `json:"body"`
	Assets      []struct {
		Name string `json:"name"`
		URL  string `json:"browser_download_url"`
	} `json:"assets"`
}

type answer struct {
	Status int            `json:"status"`
	Detail string         `json:"detail"`
	Body   map[string]any `json:"body"`
	Text   *string        `json:"text"`
	Digest *struct {
		SHA256 string `json:"sha256"`
		Length int    `json:"length"`
	} `json:"digest"`
	CacheControl string `json:"cache_control"`
}

type vectors struct {
	ReleaseSets [][]wireRelease `json:"release_sets"`
	Firmware    []struct {
		Name     string            `json:"name"`
		Route    string            `json:"route"`
		Releases int               `json:"releases"`
		Headers  map[string]string `json:"headers"`
		UID      *string           `json:"uid"`
		Params   map[string]any    `json:"params"`
		Want     answer            `json:"want"`
	} `json:"firmware"`
	Desktop []struct {
		Name     string                     `json:"name"`
		Route    string                     `json:"route"`
		Releases int                        `json:"releases"`
		Pointers map[string]json.RawMessage `json:"pointers"`
		Mode     string                     `json:"mode"`
		Params   map[string]any             `json:"params"`
		Want     answer                     `json:"want"`
	} `json:"desktop"`
	PolicyDocs []json.RawMessage `json:"policy_docs"`
	Policies   []struct {
		Name         string         `json:"name"`
		Doc          int            `json:"doc"`
		CurrentBuild *int64         `json:"current_build"`
		Platform     string         `json:"platform"`
		Want         map[string]any `json:"want"`
	} `json:"policies"`
	Previews struct {
		Cases []struct {
			Name string          `json:"name"`
			Doc  json.RawMessage `json:"doc"`
			Want struct {
				OK      map[string]any `json:"ok"`
				Landing *string        `json:"landing"`
			} `json:"want"`
		} `json:"cases"`
		Identities []struct {
			Slug     string `json:"slug"`
			Identity string `json:"identity"`
		} `json:"identities"`
	} `json:"previews"`
}

func load(t *testing.T) vectors {
	t.Helper()
	data, err := os.ReadFile("rules/testdata/vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var v vectors
	if err := json.Unmarshal(data, &v); err != nil {
		t.Fatal(err)
	}
	return v
}

func (v vectors) releases(index int) []rules.Release {
	var releases []rules.Release
	for _, w := range v.ReleaseSets[index] {
		r := rules.Release{Tag: w.Tag, Draft: w.Draft, Prerelease: w.Prerelease, PublishedAt: w.PublishedAt, Body: w.Body}
		for _, asset := range w.Assets {
			r.Assets = append(r.Assets, rules.Asset{Name: asset.Name, URL: asset.URL})
		}
		releases = append(releases, r)
	}
	return releases
}

func document(t *testing.T, raw json.RawMessage) map[string]any {
	t.Helper()
	decoder := json.NewDecoder(bytes.NewReader(raw))
	decoder.UseNumber()
	var doc map[string]any
	if err := decoder.Decode(&doc); err != nil {
		t.Fatal(err)
	}
	return doc
}

func params(values map[string]any) map[string][]string {
	out := map[string][]string{}
	for name, value := range values {
		if text, ok := value.(string); ok {
			out[name] = []string{text}
		}
	}
	return out
}
