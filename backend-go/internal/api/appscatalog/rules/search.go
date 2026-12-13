package rules

import "strings"

// SearchSort is a search order. The set is closed; an unrecognised sort parameter is
// SortDefault.
type SearchSort uint8

// The search orders.
const (
	// SortDefault is relevance then installs when there is a query, name otherwise.
	SortDefault SearchSort = iota + 1
	SortRatingDesc
	SortRatingAsc
	SortNameAsc
	SortNameDesc
	SortInstallsDesc
)

// ParseSort maps the sort parameter to an order. Python implements exactly these five
// names; anything else, including the documented "installs", is the default.
func ParseSort(raw string) SearchSort {
	switch raw {
	case "rating_desc":
		return SortRatingDesc
	case "rating_asc":
		return SortRatingAsc
	case "name_asc":
		return SortNameAsc
	case "name_desc":
		return SortNameDesc
	case "installs_desc":
		return SortInstallsDesc
	default:
		return SortDefault
	}
}

// NormalizeQuery trims and lowercases a search query; ok is false when nothing is left.
func NormalizeQuery(raw string) (query string, ok bool) {
	query = strings.ToLower(strings.TrimSpace(raw))
	return query, query != ""
}

// Matches reports whether a normalized query occurs in the app's name or description.
func Matches(it Item, query string) bool {
	return strings.Contains(strings.ToLower(it.Name), query) ||
		strings.Contains(strings.ToLower(it.Description), query)
}

// NameTier is the relevance tier of a hit: 0 exact name, 1 name prefix, 2 matched elsewhere.
func NameTier(it Item, query string) int {
	name := strings.ToLower(it.Name)
	switch {
	case name == query:
		return 0
	case strings.HasPrefix(name, query):
		return 1
	default:
		return 2
	}
}

// MeetsRating reports whether an app passes a minimum rating; an unrated app counts as 0.
func MeetsRating(it Item, minimum float64) bool { return rating(it) >= minimum }

func rating(it Item) float64 {
	if it.RatingAvg == nil {
		return 0
	}
	return *it.RatingAvg
}

// SortSearch orders search results. query is the normalized query, "" for none. Equal apps
// keep their order.
func SortSearch(items []Item, order SearchSort, query string) []Item {
	switch order {
	case SortRatingDesc:
		return stable(items, func(a, b Item) bool { return rating(a) > rating(b) })
	case SortRatingAsc:
		return stable(items, func(a, b Item) bool { return rating(a) < rating(b) })
	case SortNameAsc:
		return byName(items)
	case SortNameDesc:
		return stable(items, func(a, b Item) bool { return strings.ToLower(a.Name) > strings.ToLower(b.Name) })
	case SortInstallsDesc:
		return ByInstalls(items)
	case SortDefault:
		if query == "" {
			return byName(items)
		}
		return stable(items, func(a, b Item) bool {
			if ta, tb := NameTier(a, query), NameTier(b, query); ta != tb {
				return ta < tb
			}
			return a.Installs > b.Installs
		})
	}
	return items
}

func byName(items []Item) []Item {
	return stable(items, func(a, b Item) bool { return strings.ToLower(a.Name) < strings.ToLower(b.Name) })
}
