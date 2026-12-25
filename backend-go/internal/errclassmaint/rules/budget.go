package rules

const (
	// MaxPage is Python's Cloud Logging page size.
	MaxPage = 1000
	// MaxEntries is Python's entry budget per pass.
	MaxEntries = 60_000
	// MaxPages allows two requests per full page, including empty responses.
	MaxPages = 2 * (MaxEntries / MaxPage)
)

// PageBudget caps the number of Logging pages, including empty pages. A zero
// result means the limits are invalid or would exceed the default request budget.
func PageBudget(limit, examine int) int {
	if limit <= 0 || limit > MaxPage || examine < limit || examine > MaxEntries {
		return 0
	}
	pages := 2 * ((examine + limit - 1) / limit)
	if pages > MaxPages {
		return 0
	}
	return pages
}
