package voiceproxy

import (
	"context"
	"strings"
	"unicode"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

type latestRelease struct {
	Version     string `json:"version"`
	BuildNumber int64  `json:"build_number"`
	DownloadURL string `json:"download_url"`
	Critical    bool   `json:"is_critical"`
}

func (p Ports) latest(ctx context.Context, call apix.Call, _ empty) (latestRelease, error) {
	r, err := p.stableRelease(ctx, call)
	return latestRelease{r.Version, r.BuildNumber, r.DownloadURL, r.Critical}, err
}

func (p Ports) download(ctx context.Context, call apix.Call, _ empty) (apix.Output, error) {
	r, err := p.stableRelease(ctx, call)
	if err != nil {
		return apix.Output{}, err
	}
	return apix.Output{Status: 307, Header: map[string]string{"Location": redirectLocation(r)}}, nil
}

func (p Ports) stableRelease(ctx context.Context, call apix.Call) (Release, error) {
	releases, err := p.Releases.Live(ctx, call)
	if err != nil {
		return Release{}, &apix.Error{Status: 500, Reason: feedUnavailable, Detail: "Failed to fetch releases"}
	}
	for _, release := range releases {
		if release.Channel == "stable" {
			return release, nil
		}
	}
	return Release{}, &apix.Error{Status: 404, Reason: noLiveRelease, Detail: "No live releases found"}
}

func pythonStrip(value string) string {
	return strings.TrimFunc(value, func(r rune) bool {
		return unicode.IsSpace(r) || r >= 0x1c && r <= 0x1f
	})
}

func redirectLocation(r Release) string {
	location := pythonStrip(r.ManualDownloadURL)
	if location == "" {
		location = r.DownloadURL
		if strings.HasSuffix(location, "/Omi.zip") {
			location = strings.TrimSuffix(location, ".zip") + ".dmg"
		}
	}
	// Starlette's RedirectResponse leaves these URI delimiters and existing escapes intact.
	const safe = "-._~:/%#?=@[]!$&'()*+,;"
	const hex = "0123456789ABCDEF"
	var quoted strings.Builder
	for i := range len(location) {
		b := location[i]
		if b >= 'a' && b <= 'z' || b >= 'A' && b <= 'Z' || b >= '0' && b <= '9' || strings.IndexByte(safe, b) >= 0 {
			quoted.WriteByte(b)
		} else {
			quoted.WriteByte('%')
			quoted.WriteByte(hex[b>>4])
			quoted.WriteByte(hex[b&15])
		}
	}
	return quoted.String()
}
