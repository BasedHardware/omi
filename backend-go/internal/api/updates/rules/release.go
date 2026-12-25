package rules

import (
	"slices"
	"strings"
)

// Asset is one downloadable file of a release.
type Asset struct {
	Name string
	URL  string
}

// Release is the part of a GitHub release the rules read. A missing or null JSON field is
// the zero value.
type Release struct {
	Tag         string
	Draft       bool
	Prerelease  bool
	PublishedAt string
	Body        string
	Assets      []Asset
}

// assetURL returns the URL of the first asset with exactly this name. Names are
// case-sensitive: "omi.dmg" and "Omi.dmg" are different contracts.
func (r Release) assetURL(name string) string {
	for _, asset := range r.Assets {
		if asset.Name == name {
			return asset.URL
		}
	}
	return ""
}

// NewestFirst orders releases by published_at, newest first. The timestamps are compared as
// text, which is correct for the fixed-width UTC form GitHub and the manifest contract use;
// releases with equal timestamps keep their given order.
func NewestFirst(releases []Release) {
	slices.SortStableFunc(releases, func(a, b Release) int {
		return strings.Compare(b.PublishedAt, a.PublishedAt)
	})
}
