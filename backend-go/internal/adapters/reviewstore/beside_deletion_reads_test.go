package reviewstore

import (
	"errors"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
)

// oneFailing answers every read but the one of this collection that names the document.
type oneFailing struct{ collection, id string }

func (f oneFailing) GetMasked(collection string, ids, _ []string) ([]docstore.Snapshot, error) {
	if collection == f.collection && slices.Contains(ids, f.id) {
		return nil, errors.New("unavailable")
	}
	rows := make([]docstore.Snapshot, len(ids))
	for i, id := range ids {
		rows[i] = docstore.Snapshot{Exists: true, Fields: map[string]any{"deleted_spans": []any{map[string]any{"conversation_id": "gone"}}}}
		if id == "first" {
			rows[i].Fields["sync_merged_into"] = "second"
		}
	}
	return rows, nil
}

func (f oneFailing) ScanChildren([]string, docstore.GroupScan) ([]docstore.ScanRow, error) {
	if f.id == "unchecked" {
		return nil, errors.New("unavailable")
	}
	return nil, nil
}

// One failed read must not look like "nothing was deleted beside it", whichever of the reads it is.
func TestDeletedBesideNeedsEveryRead(t *testing.T) {
	living := onRecording("first")
	if found, err := deletedBeside(oneFailing{}, living); err != nil || !found["kept"].every {
		t.Fatalf("without a failure: %v, %v", found, err)
	}
	for _, failing := range []oneFailing{{conversationRows, "first"}, {conversationRows, "second"}, {deletionMarkers, "gone"}, {deletionMarkers, "unchecked"}} {
		if found, err := deletedBeside(failing, living); !errors.Is(err, docstore.ErrDeletionsUnread) || found != nil {
			t.Errorf("%v: %v, %v; want the refusal", failing, found, err)
		}
	}
}

func onRecording(ids ...any) map[string]docstore.Snapshot {
	return map[string]docstore.Snapshot{"kept": {Exists: true, Fields: map[string]any{"v3_recording_ids": ids}}}
}

// manyClaims is a recording that this many other conversations claim, and none of them is deleted.
type manyClaims int

func (n manyClaims) GetMasked(collection string, ids, _ []string) ([]docstore.Snapshot, error) {
	rows := make([]docstore.Snapshot, len(ids))
	if collection == conversationRows {
		claims := make([]any, n)
		for i := range claims {
			claims[i] = map[string]any{"conversation_id": strconv.Itoa(i)}
		}
		rows[0] = docstore.Snapshot{Exists: true, Fields: map[string]any{"claims": claims}}
	}
	return rows, nil
}

func (manyClaims) ScanChildren([]string, docstore.GroupScan) ([]docstore.ScanRow, error) {
	return nil, nil
}

// longChain is recordings that were merged into one another, this many in all.
type longChain int

func (n longChain) GetMasked(_ string, ids, _ []string) ([]docstore.Snapshot, error) {
	rows := make([]docstore.Snapshot, len(ids))
	for i, id := range ids {
		step, _, _ := strings.Cut(id, "-")
		rows[i] = docstore.Snapshot{Exists: true, Fields: map[string]any{}}
		if step == "0" && int(n) > 0 {
			rows[i].Fields["sync_merged_into"] = "1" + strings.TrimPrefix(id, step)
		}
	}
	return rows, nil
}

func (longChain) ScanChildren([]string, docstore.GroupScan) ([]docstore.ScanRow, error) {
	return nil, nil
}

// manyUnchecked is this many deletions that still have to be compared.
type manyUnchecked int

func (manyUnchecked) GetMasked(_ string, ids, _ []string) ([]docstore.Snapshot, error) {
	return make([]docstore.Snapshot, len(ids)), nil
}

func (n manyUnchecked) ScanChildren(_ []string, scan docstore.GroupScan) ([]docstore.ScanRow, error) {
	first := 0
	if scan.AfterPath != "" {
		last, err := strconv.Atoi(scan.AfterPath[strings.LastIndex(scan.AfterPath, "/")+1:])
		if err != nil {
			return nil, err
		}
		first = last + 1
	}
	rows := make([]docstore.ScanRow, 0, scan.Limit)
	for i := first; i < min(int(n), first+scan.Limit); i++ {
		rows = append(rows, docstore.ScanRow{Path: "users/u/deleted_conversations/" + strconv.Itoa(i), Fields: map[string]any{
			uncheckedBeside: map[string]any{"until": i, "left": []any{"of " + strconv.Itoa(i)}},
		}})
	}
	return rows, nil
}

// countedScan counts the markers that a query was given.
type countedScan struct {
	manyUnchecked
	read *int
}

func (c countedScan) ScanChildren(parent []string, scan docstore.GroupScan) ([]docstore.ScanRow, error) {
	rows, err := c.manyUnchecked.ScanChildren(parent, scan)
	*c.read += len(rows)
	return rows, err
}

func TestDeletedBesideReadsEveryUncheckedDeletion(t *testing.T) {
	for _, n := range []int{markerPage, maxBeside} {
		living := onRecording("first")
		living["of "+strconv.Itoa(n-1)] = living["kept"]
		found, err := deletedBeside(manyUnchecked(n), living)
		if err != nil || found["kept"].every || !found["of "+strconv.Itoa(n-1)].every {
			t.Errorf("%d: %v, %v; want the last one to count", n, found, err)
		}
	}
	read := 0
	if found, err := deletedBeside(countedScan{manyUnchecked(maxBeside * 2), &read}, onRecording("first")); err == nil || found != nil || read != maxBeside+1 {
		t.Errorf("many more: %v, %v after %d; want the refusal after the first one too many", found, err, read)
	}
	if found, err := deletedBeside(manyUnchecked(maxBeside+1), onRecording("first")); !errors.Is(err, docstore.ErrDeletionsUnread) || found != nil {
		t.Errorf("too many: %v, %v; want the refusal", found, err)
	}
}

func TestDeletedBesideReadsALimitedNumber(t *testing.T) {
	living := onRecording("first")
	if found, err := deletedBeside(manyClaims(maxBeside), living); err != nil || found["kept"].every {
		t.Errorf("at the limit: %v, %v", found, err)
	}
	if found, err := deletedBeside(manyClaims(maxBeside+1), living); !errors.Is(err, docstore.ErrDeletionsUnread) || found != nil {
		t.Errorf("past it: %v, %v; want the refusal", found, err)
	}
	if _, err := deletedBeside(manyClaims(0), onRecording(slices.Repeat([]any{"first"}, maxBeside+1)...)); err != nil {
		t.Errorf("one recording named often: %v", err)
	}
	many := make([]any, maxBeside/2+1)
	for i := range many {
		many[i] = "0-" + strconv.Itoa(i)
	}
	if _, err := deletedBeside(longChain(0), onRecording(many...)); err != nil {
		t.Errorf("half as many recordings: %v", err)
	}
	if _, err := deletedBeside(longChain(1), onRecording(many...)); !errors.Is(err, docstore.ErrDeletionsUnread) {
		t.Errorf("as many again that they were merged into: %v; want the refusal", err)
	}
}

// undated is a deletion, elsewhere on the recording, whose marker does not say when it was. It was written at this time.
type undated time.Time

func (u undated) GetMasked(collection string, _, _ []string) ([]docstore.Snapshot, error) {
	fields := map[string]any{"deleted_at": "x"}
	if at := time.Time(u); collection == conversationRows {
		fields = map[string]any{"deleted_spans": []any{map[string]any{"conversation_id": "gone", "start": at.Add(-time.Hour), "end": at}}}
	}
	return []docstore.Snapshot{{Exists: true, Fields: fields, UpdateTime: time.Time(u)}}, nil
}

func (undated) ScanChildren([]string, docstore.GroupScan) ([]docstore.ScanRow, error) {
	return nil, nil
}

// Such a deletion must not hide what was written long after it.
func TestAMarkerWithoutATimeCountsFromWhenItWasWritten(t *testing.T) {
	written := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)
	living := onRecording("first")
	living["kept"].Fields["started_at"], living["kept"].Fields["finished_at"] = written.Add(-3*time.Hour), written.Add(-2*time.Hour)
	found, err := deletedBeside(undated(written), living)
	if err != nil || found["kept"] != (quoted{until: written.Add(cleanupLead)}) {
		t.Errorf("%+v, %v; want the changes until a day after it hidden", found, err)
	}
}

// unchecked is such a deletion that is still to be compared with another conversation.
type unchecked struct{ undated }

func (u unchecked) ScanChildren([]string, docstore.GroupScan) ([]docstore.ScanRow, error) {
	return []docstore.ScanRow{{Path: "users/u/deleted_conversations/gone", UpdateTime: time.Time(u.undated), Fields: map[string]any{
		"deleted_at": "x", uncheckedBeside: map[string]any{"left": []any{"other"}},
	}}}, nil
}

func TestAMarkerWithoutATimeCountsFromWhenItWasWrittenAlsoWhileItIsCompared(t *testing.T) {
	written := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)
	living := onRecording("first")
	living["kept"].Fields["started_at"], living["kept"].Fields["finished_at"] = written.Add(-3*time.Hour), written.Add(-2*time.Hour)
	found, err := deletedBeside(unchecked{undated(written)}, living)
	if err != nil || found["kept"] != (quoted{until: written.Add(cleanupLead)}) {
		t.Errorf("%+v, %v; want the changes until a day after it hidden", found, err)
	}
}

// Nobody knows when such a deletion was. It hides every change of a conversation that it touches, and none elsewhere.
func TestADeletionWithoutAMarkerCountsWhereItTouches(t *testing.T) {
	end := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)
	card := map[string]any{"started_at": end.Add(-time.Hour), "finished_at": end}
	for _, touches := range []bool{true, false} {
		after := lastLine
		if !touches {
			after++
		}
		span := map[string]any{"conversation_id": "gone", "start": end.Add(after), "end": end.Add(time.Hour)}
		found := deletedFrom(map[string]any{"deleted_spans": []any{span}}, "kept", card)
		if got := quotedUntil("kept", card, found, nil); got != (quoted{every: touches}) {
			t.Errorf("%v after the end: %+v", after, got)
		}
	}
}

func TestAChangeWithoutATimeCountsAsAnOldOne(t *testing.T) {
	deleted := time.Date(2026, 12, 1, 0, 0, 0, 0, time.UTC)
	for name, tc := range map[string]struct {
		q       quoted
		created any
		want    bool
	}{
		"until the deletion":      {quoted{until: deleted}, deleted, true},
		"after it":                {quoted{until: deleted}, deleted.Add(1), false},
		"no readable time":        {quoted{until: deleted}, "2026-12-02", true},
		"nothing was deleted":     {quoted{}, "2026-12-02", false},
		"whenever it was written": {quoted{every: true}, deleted.Add(1), true},
	} {
		if got := tc.q.hides(tc.created); got != tc.want {
			t.Errorf("%s: hides = %v", name, got)
		}
	}
}

// manyMerges is this many markers of merges, and then one of a deletion.
type manyMerges int

func (manyMerges) GetMasked(string, []string, []string) ([]docstore.Snapshot, error) { return nil, nil }

func (n manyMerges) ScanChildren(_ []string, scan docstore.GroupScan) ([]docstore.ScanRow, error) {
	first := 0
	if scan.AfterPath != "" {
		last, err := strconv.Atoi(scan.AfterPath[strings.LastIndex(scan.AfterPath, "/")+1:])
		if err != nil {
			return nil, err
		}
		first = last + 1
	}
	var rows []docstore.ScanRow
	for i := first; i <= min(int(n), first+scan.Limit-1); i++ {
		row := docstore.ScanRow{Path: "users/u/deleted_conversations/" + strconv.Itoa(i), Fields: map[string]any{"deleted_at": time.Unix(int64(-i), 0)}}
		if i < int(n) {
			row.Fields["kept_by_merge"] = true
		}
		rows = append(rows, row)
	}
	return rows, nil
}

func TestTheLastDeletionIsFoundBehindManyMerges(t *testing.T) {
	for _, n := range []int{0, markerPage - 1, markerPage, maxBeside - 1} {
		rows, err := latestDeletion(manyMerges(n))
		if err != nil || len(rows) != 1 || rows[0].Fields["deleted_at"] != time.Unix(int64(-n), 0) {
			t.Errorf("%d merges: %v, %v", n, rows, err)
		}
	}
	rows, err := latestDeletion(manyMerges(maxBeside))
	if err != nil || len(rows) != 1 {
		t.Fatalf("too many merges: %v, %v", rows, err)
	}
	since := func() ([]docstore.ScanRow, error) { return rows, nil }
	if hidden, err := deletedSince(map[string]any{"created_at": time.Now()}, since); err != nil || !hidden {
		t.Errorf("too many merges: hidden = %v, %v; want it to count as a deletion of any time", hidden, err)
	}
	if rows, err := latestDeletion(oneFailing{deletionMarkers, "unchecked"}); !errors.Is(err, docstore.ErrDeletionsUnread) || rows != nil {
		t.Errorf("a failed read: %v, %v; want the refusal", rows, err)
	}
	if rows, err := latestDeletion(oneFailing{}); err != nil || rows != nil {
		t.Errorf("no deletion at all: %v, %v", rows, err)
	}
}
