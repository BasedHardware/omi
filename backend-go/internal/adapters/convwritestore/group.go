package convwritestore

import (
	"slices"
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/playback"
)

func (e *edit) separate(tx *docstore.Tx, m row) error {
	group := obj(m["capture_group"])
	if str(group["id"]) == "" {
		e.result.Body = row{"status": "unchanged"}
		return nil
	}
	e.result.Body = row{"status": "ok"}
	var excluded []string
	for _, v := range list(m["capture_group_exclusions"]) {
		excluded = append(excluded, str(v))
	}
	var members []row
	var refs []docstore.Ref
	for _, v := range list(group["members"]) {
		member := obj(v)
		id := str(member["id"])
		if id == "" || id == e.ID {
			continue
		}
		excluded = append(excluded, id)
		path, err := ref(e.uid, id)
		if err != nil {
			return err
		}
		var other row
		ok, err := tx.Get(path, &other)
		if err != nil {
			return err
		}
		if !ok || other["deleted"] == true || playback.Quarantined(other) || obj(other["capture_group"])["id"] != group["id"] {
			continue
		}
		member["started_at"] = other["started_at"]
		member["finished_at"] = other["finished_at"]
		member["source"] = other["source"]
		members = append(members, member)
		refs = append(refs, path)
	}
	slices.Sort(excluded)
	e.patch["capture_group"] = nil
	e.patch["capture_group_exclusions"] = slices.Compact(excluded)
	replacement := e.regroup(group, members)
	for _, path := range refs {
		if err := tx.Update(path, row{"capture_group": replacement}); err != nil {
			return err
		}
	}
	return nil
}

func rank(a, b row) int {
	x, y := list(a["quality_rank"]), list(b["quality_rank"])
	if len(x) > 0 && len(y) > 0 {
		return slices.CompareFunc(x, y, func(i, j any) int {
			if number(i) < number(j) {
				return -1
			}
			if number(i) > number(j) {
				return 1
			}
			return strings.Compare(str(i), str(j))
		})
	}
	left := stamp(a["finished_at"]).Sub(stamp(a["started_at"]))
	right := stamp(b["finished_at"]).Sub(stamp(b["started_at"]))
	if left > right {
		return -1
	}
	if left < right {
		return 1
	}
	return strings.Compare(str(a["id"]), str(b["id"]))
}

func (e *edit) regroup(group row, members []row) any {
	var replacement any
	if len(members) >= 2 {
		slices.SortFunc(members, func(a, b row) int {
			if n := stamp(a["started_at"]).Compare(stamp(b["started_at"])); n != 0 {
				return n
			}
			return strings.Compare(str(a["id"]), str(b["id"]))
		})
		group["members"] = members
		group["revision"] = int64(number(group["revision"])) + 1
		group["updated_at"] = e.now
		if !slices.ContainsFunc(members, func(v row) bool { return v["id"] == group["primary_id"] }) || group["kind"] == nil {
			group["primary_id"] = slices.MinFunc(members, rank)["id"]
		}
		replacement = group
	}
	return replacement
}
