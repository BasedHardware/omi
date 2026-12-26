package main

import (
	"bytes"
	"encoding/json"
	"os"
	"strconv"
	"strings"
	"testing"
	"time"
)

// get_daily_summaries and get_daily_summary (backend/database/daily_summaries.py:56-57,
// 147-172, 200-270) leave out hidden and quarantined recaps and those naming a conversation
// with a deletion marker, list and detail alike.
func TestDevReadRecapVisibility(t *testing.T) {
	c := openDevReads(t)
	w := c.expect(t, "/v1/dev/user/daily-summaries", 200)
	if got := idsOf(decodeAny(t, w.Body.Bytes()).(map[string]any)["summaries"]); got != "s1" {
		t.Errorf("summaries %s, want s1", got)
	}
	for _, id := range []string{"hidden", "quarantined", "held", "source-gone"} {
		w := c.expect(t, "/v1/dev/user/daily-summaries/"+id, 404)
		if detail(t, w) != "Daily summary not found" || strings.Contains(w.Body.String(), "Recap") {
			t.Errorf("%s: %s", id, w.Body.String())
		}
	}
}

// Python validates each nested recap item and the stats against models without extra fields
// (models/daily_summary.py:9-77), so stored extras inside them are dropped.
func TestDevReadRecapNestedFields(t *testing.T) {
	c := openDevReads(t)
	for _, path := range []string{"/v1/dev/user/daily-summaries", "/v1/dev/user/daily-summaries/s1"} {
		raw := c.expect(t, path, 200).Body.String()
		for _, secret := range []string{"SECRET", "internal_cost_usd", "raw_transcript", "hashed_key", "user_id"} {
			if strings.Contains(raw, secret) {
				t.Errorf("%s returns %q: %.300s", path, secret, raw)
			}
		}
		if !strings.Contains(raw, `"conversation_ids":["live"]`) || !strings.Contains(raw, `"total_conversations":1`) {
			t.Errorf("%s lost declared fields: %.300s", path, raw)
		}
	}
}

// A current recap, stored as Python's writer stores it, is served through the shell as Python
// serves it to a key without a memory grant (recorded in
// internal/adapters/devapistore/testdata/recap_vectors.json), minus the internal fields.
func TestDevReadRecapShape(t *testing.T) {
	data, err := os.ReadFile("../../internal/adapters/devapistore/testdata/recap_vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []struct {
		Name     string         `json:"name"`
		Doc      any            `json:"doc"`
		Redacted map[string]any `json:"redacted"`
	}
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	if err := d.Decode(&cases); err != nil {
		t.Fatal(err)
	}
	c := openDevReads(t)
	for _, tc := range cases {
		if tc.Name != "current synthesized recap" && tc.Name != "legacy status stub" {
			continue
		}
		doc := storedValue(t, tc.Doc).(map[string]any)
		id := doc["id"].(string)
		if _, err := c.fs.Raw.Doc("users/"+c.owner+"/daily_summaries/"+id).Set(t.Context(), doc); err != nil {
			t.Fatal(err)
		}
		for _, key := range []string{"notification_delivery_completed", "carry_conversation_ids", "hidden"} {
			delete(tc.Redacted, key)
		}
		var got any
		d := json.NewDecoder(c.expect(t, "/v1/dev/user/daily-summaries/"+id, 200).Body)
		d.UseNumber()
		if err := d.Decode(&got); err != nil {
			t.Fatal(err)
		}
		g, _ := json.Marshal(got)
		w, _ := json.Marshal(tc.Redacted)
		if string(g) != string(w) {
			t.Errorf("%s:\n got %s\nwant %s", tc.Name, g, w)
		}
	}
}

func storedValue(t *testing.T, v any) any {
	t.Helper()
	switch v := v.(type) {
	case json.Number:
		if n, err := v.Int64(); err == nil && !strings.ContainsAny(v.String(), ".eE") {
			return n
		}
		f, _ := v.Float64()
		return f
	case map[string]any:
		if raw, ok := v["$time"].(string); ok && len(v) == 1 {
			stamp, err := time.Parse(time.RFC3339Nano, raw)
			if err != nil {
				t.Fatal(err)
			}
			return stamp
		}
		for k, item := range v {
			v[k] = storedValue(t, item)
		}
	case []any:
		for i, item := range v {
			v[i] = storedValue(t, item)
		}
	}
	return v
}

// Deletion markers cost what deleted_ids costs (conversation_markers.py:89-206): a recap naming
// many conversations is cleared by one probe of an empty marker collection; otherwise the list
// reads them by id queries of 30 and the detail by point reads of 100.
func TestDevReadRecapMarkerReads(t *testing.T) {
	c := openDevReads(t)
	root := "users/" + c.owner + "/"
	if _, err := c.fs.Raw.Doc(root + "deleted_conversations/gone").Delete(t.Context()); err != nil {
		t.Fatal(err)
	}
	var refs []any
	for i := range 250 {
		refs = append(refs, map[string]any{"id": "wide-" + strconv.Itoa(i)})
	}
	if _, err := c.fs.Raw.Doc(root+"daily_summaries/wide").Set(t.Context(), map[string]any{
		"id": "wide", "date": "2027-01-01", "headline": "Wide", "conversation_refs": refs,
	}); err != nil {
		t.Fatal(err)
	}
	points := root + "deleted_conversations"
	read := func(path string, queries, gets int) {
		t.Helper()
		w, rpc := c.do(t, path, "Bearer "+c.token)
		if w.Code != 200 || rpc["RunQuery"] != queries || rpc[points] != gets {
			t.Errorf("%s: %d, %d queries and %d marker reads, want %d and %d (RPC %v)", path, w.Code, rpc["RunQuery"], rpc[points], queries, gets, rpc)
		}
	}
	c.expect(t, "/v1/dev/user/profile", 200) // warm the credential cache
	list := "/v1/dev/user/daily-summaries?start_date=2027-01-01"
	read(list, 2, 0)                                // the recap scan and the empty probe
	read("/v1/dev/user/daily-summaries/wide", 1, 0) // the probe
	if _, err := c.fs.Raw.Doc(root+"deleted_conversations/elsewhere").Set(t.Context(), map[string]any{"deleted_at": time.Now()}); err != nil {
		t.Fatal(err)
	}
	read(list, 2+9, 0)
	read("/v1/dev/user/daily-summaries/wide", 1, 250)
	// A page of one checks only the newest readable recap's five sources; an unreadable recap
	// costs no marker read.
	for i, id := range []string{"n1", "n2", "n3", "bad"} {
		row := map[string]any{"id": id, "date": "2028-01-0" + strconv.Itoa(5-i), "conversation_refs": refs[i*5 : i*5+5]}
		if id == "bad" {
			row["date"], row["stats"] = "2028-01-09", []any{"not stats"}
		}
		if _, err := c.fs.Raw.Doc(root+"daily_summaries/"+id).Set(t.Context(), row); err != nil {
			t.Fatal(err)
		}
	}
	// Go pages the scan by the window (two queries, two documents); Python streams the same two.
	read("/v1/dev/user/daily-summaries?start_date=2028-01-01&limit=1", 2, 5)
}
