package rules

import "strconv"

// Page is the pagination block of a list response.
type Page struct {
	Total, Count, Offset, Limit int
	HasNext, HasPrevious        bool
	// Links is set when the list was filtered by a category or capability.
	Links *PageLinks
}

// PageLinks are the neighbouring pages; nil when there is none.
type PageLinks struct{ Next, Previous *string }

// Window returns the half-open range [from, to) of a list of total items that a page shows.
func Window(total, offset, limit int) (from, to int) {
	from = min(max(offset, 0), total)
	to = min(from+max(limit, 0), total)
	return from, to
}

// Paginate describes one page. filter is the category or capability id the list was
// filtered by, "" for none; the links name it as the category parameter, as Python does for
// both.
func Paginate(total, offset, limit int, filter string) Page {
	page := Page{
		Total: total, Count: max(0, min(limit, total-offset)), Offset: offset, Limit: limit,
		HasNext: limit < total-offset, HasPrevious: offset > 0,
	}
	if filter == "" {
		return page
	}
	base := "/v2/apps?category=" + filter
	page.Links = &PageLinks{}
	if page.HasNext {
		next := base + "&offset=" + strconv.Itoa(offset+limit) + "&limit=" + strconv.Itoa(limit)
		page.Links.Next = &next
	}
	if page.HasPrevious {
		previous := base + "&offset=" + strconv.Itoa(max(offset-limit, 0)) + "&limit=" + strconv.Itoa(limit)
		page.Links.Previous = &previous
	}
	return page
}
