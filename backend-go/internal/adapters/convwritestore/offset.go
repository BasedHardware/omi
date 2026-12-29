package convwritestore

import (
	"cmp"
	"math"
	"slices"
	"sort"
)

type offset struct{ at, delta float64 }
type offsets []offset

// Use non-overlapping, unique phrases with exactly one live occurrence
// within three minutes and another nearby anchor agreeing within five seconds.
func (idx speechIndex) offsets(streams [][]spokenWord) offsets {
	counts := map[string]int{}
	for _, stream := range streams {
		for i := range stream {
			key, _ := phrase(stream, i, true)
			if key == "" {
				break
			}
			counts[key]++
		}
	}
	var found offsets
	for _, stream := range streams {
		for i := 0; i < len(stream); {
			key, end := phrase(stream, i, true)
			if key == "" {
				break
			}
			at := stream[i].at
			times := idx.anchors[key]
			j := sort.SearchFloat64s(times, at-180)
			if counts[key] == 1 && j < len(times) && times[j] <= at+180 && (j+1 == len(times) || times[j+1] > at+180) {
				found = append(found, offset{at, times[j] - at})
				i = end
			} else {
				i++
			}
		}
	}
	return agreeing(found)
}

func agreeing(found offsets) offsets {
	var kept offsets
	slices.SortFunc(found, func(a, b offset) int { return cmp.Or(cmp.Compare(a.at, b.at), cmp.Compare(a.delta, b.delta)) })
	for i, a := range found {
		for j := max(0, i-2); j < min(len(found), i+3); j++ {
			if i != j && math.Abs(a.delta-found[j].delta) <= 5 {
				kept = append(kept, a)
				break
			}
		}
	}
	return kept
}

func (o offsets) shift(at float64) float64 {
	if len(o) < 2 {
		return 0
	}
	i := sort.Search(len(o), func(i int) bool { return o[i].at >= at })
	near := slices.Clone(o[max(0, i-5):min(len(o), i+5)])
	slices.SortStableFunc(near, func(a, b offset) int { return cmp.Compare(math.Abs(a.at-at), math.Abs(b.at-at)) })
	var local []float64
	for _, a := range near[:min(5, len(near))] {
		if math.Abs(a.at-at) <= 600 {
			local = append(local, a.delta)
		}
	}
	n := len(local)
	if n == 0 {
		return 0
	}
	slices.Sort(local)
	return (local[(n-1)/2] + local[n/2]) / 2
}
