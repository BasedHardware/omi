package voiceproxy

import (
	"context"
	"fmt"
	"strings"
	"unicode"

	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

func decodePlatform(in apix.Input) (string, *apix.Error) {
	values := in.Query("platform")
	if len(values) == 0 {
		return "macos", nil
	}
	return values[len(values)-1], nil
}

func (p Ports) appcast(ctx context.Context, call apix.Call, platform string) (apix.Output, error) {
	releases, err := p.Releases.Live(ctx, call)
	if err != nil {
		return apix.Output{}, &apix.Error{Status: 503, Reason: feedUnavailable,
			Raw:    []byte("Desktop update feed is temporarily unavailable"),
			Header: map[string]string{"Content-Type": "text/plain; charset=utf-8"}}
	}
	return apix.Output{Raw: []byte(appcastXML(releases, platform)),
		Header: map[string]string{"Content-Type": "application/xml", "Cache-Control": "max-age=300"}}, nil
}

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

// Python html.escape uses &#x27; for apostrophes.

func appcastXML(releases []Release, platform string) string {
	var out strings.Builder
	out.WriteString(`<?xml version="1.0" encoding="utf-8"?>
<rss version="2.0" xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/sparkle">
  <channel>
    <title>Omi Desktop Updates</title>
    <description>Omi AI Desktop Application</description>
    <language>en</language>
`)
	escape := strings.NewReplacer("&", "&amp;", "<", "&lt;", ">", "&gt;", `"`, "&quot;", "'", "&#x27;")
	escapedPlatform := escape.Replace(platform)
	seen := make(map[string]bool)
	for _, release := range releases {
		channel := release.Channel
		if channel == "" {
			channel = "staging"
		}
		if seen[channel] {
			continue
		}
		seen[channel] = true
		writeItem(&out, release, escapedPlatform, channel, escape.Replace)
	}
	out.WriteString("  </channel>\n</rss>\n")
	return out.String()
}

func writeItem(out *strings.Builder, r Release, escapedPlatform, channel string, escape func(string) string) {
	version := escape(r.Version)
	changes := "<p>Bug fixes and improvements.</p>"
	if len(r.Changelog) != 0 {
		var list strings.Builder
		list.WriteString("<ul>")
		for _, change := range r.Changelog {
			fmt.Fprintf(&list, "<li>%s</li>", escape(change))
		}
		list.WriteString("</ul>")
		changes = list.String()
	}
	fmt.Fprintf(out, `    <item>
      <title>Omi %s</title>
      <sparkle:version>%d</sparkle:version>
      <sparkle:shortVersionString>%s</sparkle:shortVersionString>
      <description><![CDATA[%s]]></description>
      <pubDate>%s</pubDate>
      <enclosure url="%s" type="application/octet-stream" sparkle:os="%s" sparkle:edSignature="%s" />
`, version, r.BuildNumber, version, strings.ReplaceAll(changes, "]]>", "]]]]><![CDATA[>"),
		escape(r.PublishedAt), escape(r.DownloadURL), escapedPlatform, escape(r.Signature))
	if channel != "stable" {
		fmt.Fprintf(out, "      <sparkle:channel>%s</sparkle:channel>\n", escape(channel))
	}
	if r.Critical {
		out.WriteString("      <sparkle:criticalUpdate />\n")
	}
	out.WriteString("    </item>\n")
}
