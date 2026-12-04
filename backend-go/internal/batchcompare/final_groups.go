package batchcompare

import (
	"cmp"
	"maps"
	"slices"
	"strings"
)

type finalGroup struct {
	FinalConversation
}

func groupsOf(s FinalState, owner string) map[string]finalGroup {
	groups := make(map[string]finalGroup)
	for _, c := range s.Conversations {
		if c.Owner != owner {
			continue
		}
		c.Captures = slices.Clone(c.Captures)
		slices.SortFunc(c.Captures, compareCaptures)
		ids := make([]string, 0, len(c.Captures))
		for _, capture := range c.Captures {
			ids = append(ids, capture.ID)
		}
		// JSON encoding avoids ambiguity from separators in opaque IDs.
		slices.Sort(ids)
		encoded, err := CanonicalJSON(ids)
		if err != nil {
			panic(err) // an array of strings is always encodable.
		}
		key := string(encoded)
		groups[key] = finalGroup{FinalConversation: c}
	}
	return groups
}

func compareCaptures(a, b Capture) int {
	if order := cmp.Compare(a.StartUS, b.StartUS); order != 0 {
		return order
	}
	return strings.Compare(a.ID, b.ID)
}

func (r *Report) compareGroups(a, b map[string]finalGroup, strictUpload bool) {
	for _, key := range slices.Sorted(maps.Keys(a)) {
		if other, found := b[key]; found {
			r.finalMetrics("conversation", a[key].FinalMetrics, other.FinalMetrics)
			delete(a, key)
			delete(b, key)
		}
	}
	// Isolate connected regroupings by their shared capture IDs, so each
	// independent changed component can be explained and counted on its own.
	index := [2]map[string]string{captureIndex(a), captureIndex(b)}
	sides := [2]map[string]finalGroup{a, b}
	for side, groups := range sides {
		for _, key := range slices.Sorted(maps.Keys(groups)) {
			if _, exists := groups[key]; !exists {
				continue
			}
			component := collectGroups(sides, index, side, key)
			r.compareRegrouping(component[0], component[1], strictUpload)
		}
	}
}

func captureIndex(groups map[string]finalGroup) map[string]string {
	index := make(map[string]string)
	for key, group := range groups {
		for _, capture := range group.Captures {
			index[capture.ID] = key
		}
	}
	return index
}

func collectGroups(sides [2]map[string]finalGroup, index [2]map[string]string, side int, key string) [2][]finalGroup {
	type node struct {
		side int
		key  string
	}
	var component [2][]finalGroup
	pending := []node{{side, key}}
	for len(pending) > 0 {
		current := pending[len(pending)-1]
		pending = pending[:len(pending)-1]
		group, found := sides[current.side][current.key]
		if !found {
			continue
		}
		delete(sides[current.side], current.key)
		component[current.side] = append(component[current.side], group)
		other := 1 - current.side
		for _, capture := range group.Captures {
			if key, found := index[other][capture.ID]; found {
				pending = append(pending, node{other, key})
			}
		}
	}
	return component
}

func (r *Report) compareRegrouping(a, b []finalGroup, strictUpload bool) {
	left, leftCaptures, leftCuts := flattenGroups(a)
	right, rightCaptures, rightCuts := flattenGroups(b)
	before := r.GateCount
	r.finalMetrics("conversation", left, right)
	if r.GateCount == before && !strictUpload && slices.Equal(leftCaptures, rightCaptures) &&
		gapCuts(leftCaptures, leftCuts, rightCuts) {
		r.Rules[0].Explained++
		r.finalDiff("conversation", "grouping", GBSplit)
		return
	}
	r.Rules[0].Refused++
	r.finalDiff("conversation", "grouping", "")
}

func flattenGroups(groups []finalGroup) (FinalMetrics, []Capture, map[int]bool) {
	slices.SortFunc(groups, func(a, b finalGroup) int {
		return compareCaptures(a.Captures[0], b.Captures[0])
	})
	flat := FinalMetrics{Paid: make(map[string]int64)}
	var captures []Capture
	cuts := make(map[int]bool)
	for _, g := range groups {
		if len(captures) > 0 {
			cuts[len(captures)] = true
		}
		captures = append(captures, g.Captures...)
		flat.Text = append(flat.Text, g.Text...)
		flat.SpeechMS += g.SpeechMS
		for route, n := range g.Paid {
			flat.Paid[route] += n
		}
	}
	return flat, captures, cuts
}

func gapCuts(captures []Capture, a, b map[int]bool) bool {
	if len(captures) < 2 || !slices.IsSortedFunc(captures, compareCaptures) {
		return false
	}
	changed := false
	end := captures[0].EndUS
	for i := 1; i < len(captures); i++ {
		if a[i] != b[i] {
			if captures[i].StartUS <= end {
				return false
			}
			changed = true
		}
		end = max(end, captures[i].EndUS)
	}
	return changed
}
