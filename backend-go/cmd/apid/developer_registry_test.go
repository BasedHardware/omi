package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"maps"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/BasedHardware/omi/backend-go/internal/api/developer"
)

// The developer units stay out of every production file, except that developer-read.txt
// lists developer-read's eight GETs after the cumulative card routes; values-prod.yaml and
// waves.json load and route none of them.
func TestDeveloperUnitsOutsideProduction(t *testing.T) {
	const root = "../../deploy/apid/"
	files, err := filepath.Glob(root + "routes/*.txt")
	if err != nil || len(files) == 0 {
		t.Fatal("missing production route lists")
	}
	var paths, reads []string
	for _, d := range registeredUnits() {
		if strings.HasPrefix(d.Declaration.Name, "developer-") {
			for _, r := range d.Declaration.Routes {
				if d.Declaration.Name == "developer-read" {
					reads = append(reads, r.Method+" "+r.Pattern)
				}
				if r.Pattern != developer.CardsPath {
					paths = append(paths, r.Pattern)
				}
			}
		}
	}
	slices.Sort(reads)
	read := func(path string) string {
		data, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		return string(data)
	}
	if got, want := read(root+"routes/developer-read.txt"), read(root+"routes/developer-cards.txt")+strings.Join(reads, "\n")+"\n"; got != want || len(reads) != 8 {
		t.Errorf("developer-read.txt:\n%s\nwant:\n%s", got, want)
	}
	for _, path := range append(files, root+"values-prod.yaml", root+"waves.json") {
		data := read(path)
		if strings.HasSuffix(path, "/developer-read.txt") {
			data = strings.Join(strings.Split(data, "\n")[:3], "\n")
		}
		for _, name := range append(paths, "developer-goals", "developer-read", "developer-keys", "developer-write") {
			if strings.Contains(data, name) {
				t.Errorf("%s contains %s", path, name)
			}
		}
	}
}

// Loaded with developer-read.txt, developer-read mounts its eight GETs writable and every other
// route of the production allowlist mounts exactly as developer-cards.txt mounts it.
func TestDeveloperReadRouteList(t *testing.T) {
	const root = "../../deploy/apid/"
	var contract struct {
		Waves []struct {
			Allowlist []string `json:"allowlist"`
		} `json:"waves"`
	}
	data, err := os.ReadFile(root + "waves.json")
	if err != nil || json.Unmarshal(data, &contract) != nil {
		t.Fatal("waves.json", err)
	}
	units := contract.Waves[len(contract.Waves)-1].Allowlist
	dump := func(file string, units []string) map[string]manifestRoute {
		t.Helper()
		text, err := os.ReadFile(root + "routes/" + file)
		if err != nil {
			t.Fatal(err)
		}
		writes, err := parseRoutes(string(text))
		if err != nil {
			t.Fatal(err)
		}
		var out bytes.Buffer
		if err := registeredUnits().dumpRoutes(&out, ModeRoutes, units, writes); err != nil {
			t.Fatal(err)
		}
		var rows []manifestRoute
		if err := json.Unmarshal(out.Bytes(), &rows); err != nil {
			t.Fatal(err)
		}
		byRoute := map[string]manifestRoute{}
		for _, r := range rows {
			byRoute[r.Unit+" "+r.Method+" "+r.Path] = r
		}
		return byRoute
	}
	cards, reads := dump("developer-cards.txt", units), dump("developer-read.txt", append(slices.Clone(units), "developer-read"))
	added := 0
	for key, r := range reads {
		if r.Unit == "developer-read" {
			added++
			if !r.Mountable || !r.Writable || r.Method != "GET" {
				t.Errorf("%s: %+v", key, r)
			}
		} else if cards[key] != r {
			t.Errorf("%s: %+v, with developer-cards.txt %+v", key, r, cards[key])
		}
	}
	if added != 8 || len(reads) != len(cards)+8 {
		t.Errorf("%d developer-read routes, %d rows against %d", added, len(reads), len(cards))
	}
}

func (c *cardBench) deepRows(t *testing.T) {
	t.Helper()

	ctx := t.Context()
	collection := c.fs.Raw.Collection("users/" + c.owner + "/conversations")
	fixture, err := collection.Doc("z").Get(ctx)
	if err != nil {
		t.Fatal(err)
	}
	writer := c.fs.Raw.BulkWriter(ctx)
	for i := range 504 {
		row := fixture.Data()
		delete(row, "transcript_segments")
		id := fmt.Sprintf("deep-%03d", i)
		row["id"], row["folder_id"] = id, "deep"
		if _, err = writer.Set(collection.Doc(id), row); err != nil {
			t.Fatal(err)
		}
	}
	writer.End()
}

func TestDeveloperSharedLimits(t *testing.T) {
	c, _ := openCards(t, false)
	subject := ":dev:" + c.owner + ":developer_api:" + c.keyID
	route := "rl:dev:conversations_read" + subject
	total := "rl:dev:conversation_reads_total" + subject
	c.request(t, "/v1/dev/user/profile", c.token, 403)
	if !c.redisDo(t, "GET", route).Nil {
		t.Fatal("denied profile spent quota")
	}
	c.redisDo(t, "SET", total, "60", "EX", "75")
	c.request(t, "/v1/dev/user/daily-summaries", c.token, 429)
	if !c.redisDo(t, "GET", route).Nil {
		t.Fatal("summary spent route quota after aggregate denial")
	}
	c.redisDo(t, "DEL", total)
	c.request(t, "/v1/dev/user/daily-summaries", c.token, 200)
	if c.redisDo(t, "GET", route).Str != "1" || c.redisDo(t, "GET", total).Str != "1" {
		t.Fatal("summary must spend each quota once")
	}
	c.request(t, "/v1/dev/key", c.token, 200)
	if c.redisDo(t, "GET", "rl:dev:key_read:app:developer_api:key:"+c.keyID).Str != "1" {
		t.Fatal("introspection quota subject")
	}
	c.grant(t, []string{"goals:read"})
	c.redisDo(t, "DEL", "dev_api_key:"+c.hash)
	c.request(t, "/v1/dev/user/goals", c.token, 200)
}

func (c *cardBench) seedSpeakers(t *testing.T, data []byte) {
	t.Helper()
	var docs map[string]map[string]any
	if err := json.Unmarshal(data, &docs); err != nil {
		t.Fatal(err)
	}
	for suffix, fields := range docs {
		ref := c.fs.Raw.Doc(strings.TrimSuffix("users/"+c.owner+"/"+suffix, "/"))
		if suffix == "conversations/z" {
			snapshot, err := ref.Get(t.Context())
			if err != nil {
				t.Fatal(err)
			}
			for _, raw := range fixtureValue[[]any](t, fields["transcript_segments"]) {
				segment := fixtureValue[map[string]any](t, raw)
				segment["speaker_id"] = int64(fixtureValue[float64](t, segment["speaker_id"]))
			}
			row := snapshot.Data()
			row["transcript_segments"] = fields["transcript_segments"]
			fields = row
		}
		if _, err := ref.Set(t.Context(), fields); err != nil {
			t.Fatal(err)
		}
	}
}

func decodeCardJSON(data []byte, target any) error {
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.UseNumber()
	return decoder.Decode(target)
}

func TestDeveloperCardParity(t *testing.T) {
	c, lines := openCards(t, true)
	for _, line := range lines {
		var tc struct {
			Scenario    string          `json:"scenario"`
			SpeakerDocs json.RawMessage `json:"speaker_docs"`
			Cost        struct {
				Reads  int `json:"firestore_reads"`
				Writes int `json:"firestore_writes"`
			} `json:"cost"`
			Query   string            `json:"query"`
			Body    any               `json:"body"`
			Status  int               `json:"status"`
			Headers map[string]string `json:"headers"`
		}
		if err := decodeCardJSON(line, &tc); err != nil {
			t.Fatal(err)
		}
		if tc.SpeakerDocs != nil {
			c.seedSpeakers(t, tc.SpeakerDocs)
		}
		key := c.prepare(t, tc.Scenario)
		w, rpc := c.request(t, tc.Query, key, tc.Status)
		if tc.Scenario == "detail" || tc.Query == "/z?include_transcript=true" && tc.Status == 200 || tc.Query == "/missing" {
			// Each masked lookup here returns zero or one document and costs one read.
			reads := rpc["account_deletions"] + rpc["users"] + rpc["RunQuery"]
			for path, n := range rpc {
				if strings.HasPrefix(path, "users/") {
					reads += n
				}
			}
			t.Logf("%s %s reads/writes Go %d/%d Python %d/%d RPC %v", tc.Scenario, tc.Query, reads, rpc["writes"], tc.Cost.Reads, tc.Cost.Writes, rpc)
			if reads > tc.Cost.Reads || rpc["writes"] != tc.Cost.Writes || rpc["query documents"] > rpc["RunQuery"] || rpc["unparsed"] != 0 {
				t.Error("unexpected detail cost")
			}
		}
		if tc.Scenario == "cold" || tc.Scenario == "warm" {
			// One non-empty content query, empty marker and folder queries, and the credential lookup on a miss.
			reads := rpc["account_deletions"] + rpc["query documents"] + 2
			t.Logf("%s reads/writes Go %d/%d Python %d/%d RPC %v", tc.Scenario, reads, rpc["writes"], tc.Cost.Reads, tc.Cost.Writes, rpc)
			if reads > tc.Cost.Reads || rpc["writes"] != tc.Cost.Writes {
				t.Error("unexpected card cost")
			}
		}
		headers := map[string]string{}
		for k := range w.Header() {
			if !strings.EqualFold(k, "Content-Length") && !strings.EqualFold(k, "X-Request-Id") {
				headers[strings.ToLower(k)] = w.Header().Get(k)
			}
		}
		if !maps.Equal(headers, tc.Headers) {
			t.Errorf("%s headers %v want %v", tc.Query, headers, tc.Headers)
		}
		var got any
		if err := decodeCardJSON(w.Body.Bytes(), &got); err != nil {
			t.Fatal(err)
		}
		canonical := func(v any) string {
			data, err := json.Marshal(v)
			if err != nil {
				t.Fatal(err)
			}
			return string(data)
		}
		if canonical(got) != canonical(tc.Body) {
			t.Errorf("%s got %s want %s", tc.Query, canonical(got), canonical(tc.Body))
		}
	}
}
