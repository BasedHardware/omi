package speakerstailstore

import (
	"cmp"
	"math"
	"slices"
	"sort"
)

type clockAnchor struct{ at, delta float64 }

// A device clock can drift. Use long unique phrases to locate the copy,
// requiring two nearby estimates to agree before adjusting any match.
func anchorIndex(covers [][]timedWord) map[string][]float64 {
	index := map[string][]float64{}
	for _, line := range covers {
		for i, w := range line {
			key, n := phrase(line[i:], true)
			if n == 0 {
				break
			}
			index[key] = append(index[key], w.at)
		}
	}
	if len(index) == 0 {
		return nil
	}
	for _, times := range index {
		slices.Sort(times)
	}
	return index
}

func clockAnchors(covers, streams [][]timedWord) []clockAnchor {
	index := anchorIndex(covers)
	if len(index) == 0 {
		return nil
	}
	counts := map[string]int{}
	for _, line := range streams {
		for i := range line {
			key, n := phrase(line[i:], true)
			if n == 0 {
				break
			}
			counts[key]++
		}
	}
	var found []clockAnchor
	for _, line := range streams {
		for i := 0; i < len(line); {
			key, n := phrase(line[i:], true)
			if n == 0 {
				break
			}
			times, at := index[key], line[i].at
			j := sort.SearchFloat64s(times, at-180)
			if counts[key] == 1 && j < len(times) && times[j] <= at+180 && (j+1 == len(times) || times[j+1] > at+180) {
				found = append(found, clockAnchor{at, times[j] - at})
				i += n
			} else {
				i++
			}
		}
	}
	return agreeing(found)
}

func agreeing(found []clockAnchor) []clockAnchor {
	slices.SortFunc(found, func(a, b clockAnchor) int { return cmp.Or(cmp.Compare(a.at, b.at), cmp.Compare(a.delta, b.delta)) })
	var kept []clockAnchor
	for i, a := range found {
		for j := max(0, i-2); j < min(len(found), i+3); j++ {
			if j != i && math.Abs(found[j].delta-a.delta) <= 5 {
				kept = append(kept, a)
				break
			}
		}
	}
	return kept
}

func clockShift(clock []clockAnchor, at float64) float64 {
	if len(clock) < 2 {
		return 0
	}
	i, _ := slices.BinarySearchFunc(clock, at, func(a clockAnchor, b float64) int { return cmp.Compare(a.at, b) })
	nearby := slices.Clone(clock[max(0, i-5):min(len(clock), i+5)])
	slices.SortStableFunc(nearby, func(a, b clockAnchor) int { return cmp.Compare(math.Abs(a.at-at), math.Abs(b.at-at)) })
	var offsets []float64
	for _, a := range nearby[:min(5, len(nearby))] {
		if math.Abs(a.at-at) <= 600 {
			offsets = append(offsets, a.delta)
		}
	}
	n := len(offsets)
	if n == 0 {
		return 0
	}
	slices.Sort(offsets)
	return (offsets[n/2] + offsets[(n-1)/2]) / 2
}
