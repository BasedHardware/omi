package rules

import (
	"math"
	"sort"
	"strconv"
)

// Score ranks an app for the catalog:
// ((rating_avg / 5) squared) * ln(1 + rating_count) * sqrt(ln(1 + installs)), rounded to four
// decimals. Negative install counts (counter drift) count as zero.
func Score(it Item) float64 {
	rating := 0.0
	if it.RatingAvg != nil {
		rating = *it.RatingAvg
	}
	factor := (rating / 5) * (rating / 5)
	score := factor * math.Log(1+float64(it.RatingCount)) * math.Sqrt(math.Log(1+float64(max(0, it.Installs))))
	return roundTo4(score)
}

// roundTo4 rounds to four decimals the way Python's round does: correctly, on the exact
// binary value.
func roundTo4(x float64) float64 {
	if math.IsNaN(x) || math.IsInf(x, 0) {
		return x
	}
	rounded, err := strconv.ParseFloat(strconv.FormatFloat(x, 'f', 4, 64), 64)
	if err != nil {
		return x
	}
	return rounded
}

// WeightedRating is the Bayesian rating the reviewed lists sort by: a prior of five
// ratings at 3.0.
func WeightedRating(it Item) float64 {
	const prior, weight = 3.0, 5.0
	rating := 0.0
	if it.RatingAvg != nil {
		rating = *it.RatingAvg
	}
	votes := float64(it.RatingCount)
	return votes/(votes+weight)*rating + weight/(votes+weight)*prior
}

// ByScore orders apps by score, then installs, highest first. Equal apps keep their order.
func ByScore(items []Item) []Item {
	scores := make(map[int]float64, len(items))
	for _, it := range items {
		scores[it.Index] = Score(it)
	}
	return stable(items, func(a, b Item) bool {
		if scores[a.Index] != scores[b.Index] {
			return scores[a.Index] > scores[b.Index]
		}
		return max(0, a.Installs) > max(0, b.Installs)
	})
}

// ByInstalls orders apps by installs, highest first. Equal apps keep their order.
func ByInstalls(items []Item) []Item {
	return stable(items, func(a, b Item) bool { return a.Installs > b.Installs })
}

// ByWeightedRating orders apps by weighted rating, highest first. Equal apps keep their order.
func ByWeightedRating(items []Item) []Item {
	return stable(items, func(a, b Item) bool { return WeightedRating(a) > WeightedRating(b) })
}

// stable returns a sorted copy; the input is not changed.
func stable(items []Item, before func(a, b Item) bool) []Item {
	sorted := append([]Item(nil), items...)
	sort.SliceStable(sorted, func(i, j int) bool { return before(sorted[i], sorted[j]) })
	return sorted
}
