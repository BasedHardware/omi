package rules

const (
	// MaxPage is Python's Cloud Logging page size.
	MaxPage = 1000
	// MaxEntries is Python's entry budget per pass.
	MaxEntries = 60_000
)

// PageBudget caps the number of Logging pages, including empty pages. A zero
// result means the limits are invalid or would exceed the default request budget.
func PageBudget(limit, examine int) int {
	if limit <= 0 || limit > MaxPage || examine < limit || examine > MaxEntries {
		return 0
	}
	pages := (examine + limit - 1) / limit
	if pages > MaxEntries/MaxPage {
		return 0
	}
	return pages
}
