package rules

import (
	"bytes"
	"slices"
)

// WALRange is a half-open interval in 16 kHz mono PCM samples.
type WALRange struct{ Start, End int }

// WALRate is the sample rate of canonical mono phone audio.
const (
	WALRate       = 16000
	anchorSamples = WALRate / 4
)

// SharedWAL mirrors Python's wal_overlap.shared_samples. Filename clocks are
// rounded to seconds. A nearby clock only bounds the search for a unique,
// nonconstant anchor. Every sample removed must compare equal at that alignment.
func SharedWAL(incoming, prior []byte, offset int) []WALRange {
	first := max(0, -offset-WALRate)
	last := min(len(prior)/2-anchorSamples, len(incoming)/2-anchorSamples-offset+WALRate)
	var matches []WALRange
	var alignment int
	for at := first; at <= last; {
		pos := uniqueAnchor(incoming, prior, at, offset)
		if pos < 0 {
			if at == last {
				break
			}
			at = min(last, at+anchorSamples/2)
			continue
		}
		if len(matches) > 0 && pos-at != alignment {
			return nil
		}
		alignment = pos - at
		start, end := pos, pos+anchorSamples
		for start > max(0, alignment) && sameSample(incoming, prior, start-1, alignment) {
			start--
		}
		limit := min(len(incoming)/2, len(prior)/2+alignment)
		for end < limit && sameSample(incoming, prior, end, alignment) {
			end++
		}
		matches = append(matches, WALRange{start, end})
		at = end - alignment
	}
	return matches
}

func sameSample(a, b []byte, i, offset int) bool {
	x, y := 2*i, 2*(i-offset)
	return a[x] == b[y] && a[x+1] == b[y+1]
}

func uniqueAnchor(incoming, prior []byte, at, offset int) int {
	needle := prior[2*at : 2*(at+anchorSamples)]
	if bytes.Equal(needle[2:], needle[:len(needle)-2]) {
		return -1
	}
	lo, hi := max(0, at+offset-WALRate), min(len(incoming)/2, at+offset+WALRate+anchorSamples)
	window := incoming[2*lo : 2*hi]
	pos := bytes.Index(window, needle)
	if pos < 0 || pos%2 != 0 || bytes.Contains(window[pos+1:], needle) {
		return -1
	}
	left, right := max(0, at-2*WALRate), min(len(prior)/2, at+2*WALRate+anchorSamples)
	if bytes.Contains(prior[2*left:2*(at+anchorSamples)-1], needle) || bytes.Contains(prior[2*at+1:2*right], needle) {
		return -1
	}
	return lo + pos/2
}

// UncoveredWAL returns the complement of the union, including one-sample gaps.
func UncoveredWAL(count int, matches []WALRange) []WALRange {
	slices.SortFunc(matches, func(a, b WALRange) int { return a.Start - b.Start })
	var keep []WALRange
	cursor := 0
	for _, span := range matches {
		if cursor < span.Start {
			keep = append(keep, WALRange{cursor, span.Start})
		}
		cursor = max(cursor, span.End)
	}
	if cursor < count {
		keep = append(keep, WALRange{cursor, count})
	}
	return keep
}
