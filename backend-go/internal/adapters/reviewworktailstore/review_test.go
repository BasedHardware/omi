package reviewworktailstore

import (
	"fmt"
	"strings"
	"testing"
	"time"
)

func TestReviewAnswers(t *testing.T) {
	f := live(t)
	for _, kind := range []string{"agent_proposal", "spelling"} {
		id := kind + ":q"
		item := doc{"item_id": id, "kind": kind, "title": "question", "created_at": f.store.clock.Now(), kind: doc{"options": []string{"A"}}}
		f.seed(t, "review_proposals/"+hash(id), doc{"item": item, "source": doc{"edit_key": "k"}, "status": "pending", "evidence_version": "v1"})
	}
	one := f.call(t, "GET /v1/review/items", "", "", 200)
	two := f.call(t, "GET /v2/review/items", "", "", 200)
	if len(array(one["items"])) != 1 || len(array(two["items"])) != 2 {
		t.Fatal(one, two)
	}
	f.call(t, "POST /v1/review/items/agent_proposal:q/answer", `{"not_sure":true}`, "", 409)
	const answer = "POST /v1/review/items/spelling:q/answer"
	f.call(t, answer, `{"spelling":{"value":"B"}}`, "", 409)
	for range 2 {
		d := f.call(t, answer, `{"spelling":{"value":"A"}}`, "", 200)
		if d["applied"] != true || num(d["remaining_today"]) != 2 {
			t.Fatal(d)
		}
	}
	f.call(t, answer, `{"not_sure":true}`, "", 409)
	f.call(t, "POST /v2/review/items/agent_proposal:q/answer", `{"agent_proposal":{"decision":"dismiss"}}`, "", 200)
	if f.effects.resolved.Load() != 2 {
		t.Fatal("wrong number of decisions")
	}
	task := f.call(t, "POST /v1/candidates", proposal, "review", 200)
	f.call(t, "GET /v1/review/items", "", "", 200)
	d := f.call(t, "POST /v1/review/items/task:"+str(task["candidate_id"])+"/answer", `{"task":{"decision":"accept","edited_description":"edited"}}`, "", 200)
	if num(d["remaining_today"]) != 0 || len(array(f.call(t, "GET /v1/review/items", "", "", 200)["items"])) != 0 {
		t.Fatal(d)
	}
}

func TestOpenLoopRace(t *testing.T) {
	f := live(t)
	const route = "POST /v1/review/open-loops/2026-01-02/task-x/answer"
	f.seed(t, "open_loop_cards/2026-01-02", doc{"data": []any{doc{"id": "task-x", "state": "pending", "loop_id": "x", "question": "Send proposal?"}}})
	f.seed(t, "open_loops/x", doc{"data": doc{"id": "x", "task_link": "model", "linked_task_title": "Send proposal", "linked_task_id": "t"}})
	f.call(t, strings.Replace(route, "2026-01-02", "2026-02-29", 1), `{"action":"done"}`, "", 422)
	codes := make(chan int, 2)
	for range 2 {
		go func() { codes <- f.send(t.Context(), f.uid, route, `{"action":"done"}`, "").Code }()
	}
	a, b := <-codes, <-codes
	if min(a, b) != 200 || max(a, b) != 409 || f.effects.completed.Load() != 1 {
		t.Fatal(a, b)
	}
	if f.read(t, "open_loops/x")["status"] != "resolved" {
		t.Fatal("loop state")
	}
}

func TestJournalAndEntities(t *testing.T) {
	f := live(t)
	f.seed(t, "people/p", doc{"name": "New"})
	f.seed(t, "conversations/c", doc{"transcript_segments": []any{doc{"person_id": "p"}}})
	state := func(name string) doc { return doc{"name": doc{"present": true, "value": name}} }
	edit := doc{"collection": "people", "document_id": "p", "before": state("Old"), "after": state("New")}
	f.seed(t, "review_changes/"+hash("ch"), doc{"change": doc{"change_id": "ch", "undone": false}, "created_at": f.store.clock.Now(), "edits": []any{edit}, "edit_key": "k"})
	const base = "POST /v1/review/changes/ch/"
	for range 2 {
		f.call(t, base+"undo", "", "", 200)
	}
	if f.read(t, "people/p")["name"] != "Old" {
		t.Fatal("undo")
	}
	f.call(t, base+"redo", "", "", 200)
	if f.call(t, "GET /v1/entities/person:p/page", "", "", 200)["name"] != "New" {
		t.Fatal("redo")
	}
	f.call(t, "POST /v1/entities/person:p/corrections", `{"text":"  "}`, "", 422)
	f.call(t, "POST /v1/entities/person:p/corrections", `{"text":"corrected"}`, "", 204)
	if len(array(f.call(t, "GET /v1/conversations/c/entities", "", "", 200)["entities"])) != 1 || f.effects.corrected.Load() != 1 {
		t.Fatal("entities")
	}
	f.seed(t, "people/p", doc{"name": "Changed"})
	f.call(t, base+"undo", "", "", 409)
}

func (f *fixture) attention(t *testing.T, id string) {
	t.Helper()
	f.seed(t, "conversations/"+id, doc{"status": "processing", "created_at": f.store.clock.Now()})
	f.seed(t, attention+"/"+id, doc{"active": true, "retryable": true, "generation": "0:0:", "conversation_id": id, "seen": false, "created_at": f.store.clock.Now()})
}

func TestPendingAndRetry(t *testing.T) {
	f := live(t)
	f.attention(t, "a")
	job := "job-" + f.uid
	for _, args := range [][]string{{"ZADD", "pending_sync_jobs:" + f.uid, "1", job, "2", "foreign-" + job}, {"SET", "sync_job:" + job, `{"uid":"` + f.uid + `","status":"queued","created_at":1,"updated_at":2}`}, {"SET", "sync_job:foreign-" + job, `{"uid":"other","status":"queued"}`}} {
		if _, err := f.store.cache.Do(t.Context(), args...); err != nil {
			t.Fatal(err)
		}
	}
	d := f.call(t, "GET /v1/pending-work", "", "", 200)
	if num(d["attention_unseen_count"]) != 1 || len(array(d["items"])) != 2 {
		t.Fatal(d)
	}
	const retry = "POST /v1/attention-items/a/retry"
	for range 2 {
		if f.call(t, retry, "", "key", 200)["state"] != "succeeded" {
			t.Fatal("unexpected state")
		}
	}
	f.attention(t, "b")
	f.attention(t, "stale")
	f.seed(t, "conversations/stale", doc{"finalization_revision": 1})
	if f.call(t, "POST /v1/attention-items/stale/retry", "", "", 409)["state"] != "not_retryable" {
		t.Fatal("stale generation")
	}
	for range 2 {
		result := f.call(t, "POST /v1/attention-items/retry-all", `{"idempotency_key":"batch"}`, "", 200)
		if len(array(result["operations"])) != 1 {
			t.Fatal(result)
		}
	}
	if f.effects.retried.Load() != 2 {
		t.Fatal("reprocessed replay")
	}
}

// Neither undo nor redo writes to a row with the mark, also when the change holds a fence that
// allows an exact restore of a hidden row.
func TestNoUndoOnAnEarlyRecording(t *testing.T) {
	f := live(t)
	state := func(title string) doc { return doc{"structured.title": doc{"present": true, "value": title}} }
	for name, mark := range map[string]doc{"flag": {"pre_pairing_quarantined": true}, "reason": {"home_hidden_reason": "pre_account_untrusted_capture"}} {
		mark["structured"] = doc{"title": "New"}
		f.seed(t, "conversations/"+name, mark)
		row := f.read(t, "conversations/"+name)
		for kind, fences := range map[string]any{
			"plain": nil, "exact": []any{doc{"collection": "conversations", "document_id": name, "after": digest(row), "before": digest(row)}},
		} {
			id := name + "-" + kind
			f.seed(t, "review_changes/"+hash(id), doc{
				"change": doc{"change_id": id, "undone": false}, "created_at": f.store.clock.Now(), "edit_key": id, "reversal_fences": fences,
				"edits": []any{doc{"collection": "conversations", "document_id": name, "before": state("Old"), "after": state("New")}},
			})
			f.call(t, "POST /v1/review/changes/"+id+"/undo", "", "", 409)
			f.seed(t, "review_changes/"+hash(id), doc{
				"change": doc{"change_id": id, "undone": true}, "created_at": f.store.clock.Now(), "edit_key": id, "reversal_fences": fences,
				"edits": []any{doc{"collection": "conversations", "document_id": name, "before": state("New"), "after": state("Old")}},
			})
			f.call(t, "POST /v1/review/changes/"+id+"/redo", "", "", 409)
		}
		if title := obj(f.read(t, "conversations/"+name)["structured"])["title"]; title != "New" {
			t.Errorf("%s: %v", name, title)
		}
	}
}

// A settled change is answered with its text, so what it shows is checked before that.
func TestASettledChangeOfAnEarlyRecordingIsRefused(t *testing.T) {
	f := live(t)
	for id, mark := range map[string]doc{
		"flag": {"pre_pairing_quarantined": true}, "reason": {"home_hidden_reason": "pre_account_untrusted_capture"}, "later": {"title": "x"},
	} {
		f.seed(t, "conversations/"+id, mark)
		f.seed(t, "action_items/of-"+id, doc{"conversation_id": id})
		f.seed(t, "action_items/own-"+id, mark)
		f.seed(t, "memory_items/"+id, doc{"promotion": mark})
		from := func(source doc) doc { return doc{"memory_id": "absent", "evidence": []any{source}} }
		ref := func(kind, id string) []any { return []any{doc{"type": kind, "id": id}} }
		edit := func(collection, id string) doc {
			return doc{"edits": []any{doc{"collection": collection, "document_id": id}}}
		}
		refs := map[string][]any{"ref": ref("conversation", id), "task": ref("task", "of-"+id), "own-task": ref("task", "own-"+id)}
		for name, fields := range map[string]doc{
			"ref": {}, "task": {}, "own-task": {}, "edit": edit("conversations", id), "edit-task": edit("action_items", "of-"+id),
			"speech":        {"transcript_overlay": doc{"conversation_id": id}},
			"cited":         {"memory_hygiene": doc{"edit": doc{"evidence": []any{"conversations/" + id + "#s1"}}}},
			"rewrite":       {"before": from(doc{"conversation_id": id})},
			"rewrite-saved": {"before": from(doc{"source_type": "conversation", "source_id": id})},
			"merge":         {"before": []any{from(doc{"conversation_id": "later"}), from(doc{"conversation_id": id})}},
			"cleanup":       {"memory_hygiene": doc{"before": doc{"absent": from(doc{"conversation_id": id})}}},
			"active":        {"active_memory_id": id}, "active-both": {"active_memory_ids": []any{"later", id}},
			"before":  {"before": doc{"memory_id": id}},
			"cleaned": {"memory_hygiene": doc{"before": doc{id: nil}}}, "closed": {"memory_hygiene": doc{"after": doc{id: nil}}},
		} {
			for undone, action := range map[bool]string{false: "redo", true: "undo"} {
				change := name + "-" + id + "-" + action
				fields["change"] = f.sealed(t, doc{"change_id": change, "title": "zebrafish", "undone": undone, "refs": refs[name]})
				fields["created_at"] = f.store.clock.Now()
				f.seed(t, "review_changes/"+hash(change), fields)
				want := 409
				if id == "later" {
					want = 200
				}
				answer := f.send(t.Context(), f.uid, "POST /v1/review/changes/"+change+"/"+action, "", "")
				if told := strings.Contains(answer.Body.String(), "zebrafish"); answer.Code != want || told != (want == 200) {
					t.Errorf("%s: %d %s", change, answer.Code, answer.Body)
				}
			}
		}
	}
}

func (f *fixture) sealed(t *testing.T, d doc) doc {
	t.Helper()
	tx := &transaction{owner: f.uid, codec: f.store.codec}
	envelope := tx.seal(d)
	if tx.err != nil {
		t.Fatal(tx.err)
	}
	return envelope
}

// A recording with the pre-pairing mark gives no retry, no task and no entities.
func TestAnEarlyRecordingIsNotThere(t *testing.T) {
	f := live(t)
	f.attention(t, "a")
	for _, mark := range []doc{{"pre_pairing_quarantined": true}, {"home_hidden_reason": "pre_account_untrusted_capture"}} {
		mark["structured"] = doc{"action_items": []any{"write"}}
		f.seed(t, "conversations/a", mark)
		f.call(t, "POST /v1/attention-items/a/retry", "", "key", 404)
		f.call(t, "POST /v1/candidates/from-conversation", `{"conversation_id":"a","action_item_index":0,"expected_description":"write"}`, "summary", 404)
		f.call(t, "GET /v1/conversations/a/entities", "", "", 404)
	}
	if f.effects.retried.Load() != 0 {
		t.Fatal("reprocessed")
	}
}

func TestLeaseTakeover(t *testing.T) {
	f := live(t)
	f.attention(t, "a")
	id := hash("a:0:0:")
	path := "conversations/a/processing_retry_claims/" + id
	f.seed(t, path, doc{"attempt": 1, "state": "in_progress", "operation_id": id + ":1", "lease_expires_at": f.store.clock.Now().Add(-time.Minute)})
	d := f.call(t, "POST /v1/attention-items/a/retry", "", "new", 200)
	if d["operation_id"] != id+":2" || f.read(t, path+"/attempts/"+id+":1")["state"] != "failed" {
		t.Fatal(d)
	}
}

func TestCacheOutageAfterCommit(t *testing.T) {
	f := live(t)
	failures := 0
	f.store.CacheFailure = func() { failures++ }
	if err := f.store.cache.Close(); err != nil {
		t.Fatal(err)
	}
	task := f.call(t, "POST /v1/candidates", proposal, "review", 200)
	f.call(t, "GET /v1/review/items", "", "", 200)
	d := f.call(t, "POST /v1/review/items/task:"+str(task["candidate_id"])+"/answer", `{"task":{"decision":"accept"}}`, "", 200)
	if failures != 4 || d["applied"] != true {
		t.Fatal(failures, d)
	}
}

func TestEntitiesFromEncodedSpeech(t *testing.T) {
	f := live(t)
	f.seed(t, "people/p", doc{"name": "Speaker"})
	blob, err := f.store.codec.Seal(f.uid, []byte(`[{"person_id":"p","text":"spoken"}]`))
	if err != nil {
		t.Fatal(err)
	}
	f.seed(t, "conversations/c", doc{"data_protection_level": "enhanced", "transcript_segments": blob})
	const route = "GET /v1/conversations/c/entities"
	if len(array(f.call(t, route, "", "", 200)["entities"])) != 1 {
		t.Fatal("missing speaker")
	}
	f.seed(t, "conversations/c", doc{"data_protection_level": "enhanced", "transcript_segments": "bad"})
	f.call(t, route, "", "", 503)
}

func TestOrganizationSources(t *testing.T) {
	f := live(t)
	const page = "GET /v1/entities/org/page"
	const chips = "GET /v1/conversations/c/entities"
	f.seed(t, "knowledge_nodes/org", doc{"node_type": "organization", "label": "Team", "memory_ids": []any{"m"}})
	f.seed(t, "conversations/c", doc{"entity_ids": []any{"org"}})
	f.seed(t, "memories/m", doc{"id": "m"})
	if f.call(t, page, "", "", 200)["name"] != "Team" || len(array(f.call(t, chips, "", "", 200)["entities"])) != 1 {
		t.Fatal("expected team")
	}
	f.seed(t, "memory_items/m", doc{"status": "tombstoned"})
	f.call(t, page, "", "", 404)
	if len(array(f.call(t, chips, "", "", 200)["entities"])) != 0 {
		t.Fatal("expected no entities")
	}
	f.seed(t, "knowledge_nodes/org", doc{"node_type": "organization", "label": "Team", "conversation_ids": []any{"c"}})
	f.call(t, page, "", "", 200)
	f.seed(t, "deleted_conversations/c", doc{"deleted": true})
	f.call(t, page, "", "", 404)
}

func TestPageRelationRequiresSupport(t *testing.T) {
	f := live(t)
	const page = "GET /v1/entities/org/page"
	f.seed(t, "knowledge_nodes/org", doc{"node_type": "organization", "label": "Team"})
	f.seed(t, "people/p", doc{"name": "Anne"})
	f.seed(t, "knowledge_edges/e", doc{"source_id": "org", "target_id": "person:p", "memory_ids": []any{"m"}})
	f.seed(t, "memories/m", doc{"id": "m"})
	if len(array(f.call(t, page, "", "", 200)["people"])) != 1 {
		t.Fatal("missing supported relation")
	}
	f.seed(t, "memory_historical_overrides/m", doc{"status": "tombstoned"})
	if len(array(f.call(t, page, "", "", 200)["people"])) != 0 {
		t.Fatal("unsupported relation")
	}
}

func TestPageReturnsSupportedPrefixAtCitationLimit(t *testing.T) {
	f := live(t)
	f.seed(t, "knowledge_nodes/org", doc{"node_type": "organization", "label": "Team"})
	f.seed(t, "people/p", doc{"name": "Anne"})
	f.seed(t, "knowledge_edges/a", doc{"source_id": "org", "target_id": "person:p"})
	for i := range 100 {
		key := fmt.Sprintf("e%03d", i)
		f.seed(t, "knowledge_edges/"+key, doc{"source_id": "org", "target_id": "person:" + key, "memory_ids": []any{key + "a", key + "b", key + "c"}})
	}
	if len(array(f.call(t, "GET /v1/entities/org/page", "", "", 200)["people"])) != 1 {
		t.Fatal("missing supported prefix")
	}
}
