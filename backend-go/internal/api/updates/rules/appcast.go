package rules

import "strings"

// Change is one changelog line with its kind.
type Change struct {
	Type    string
	Message string
}

// AppcastItem is one release in the Sparkle feed.
type AppcastItem struct {
	Version      string
	ShortVersion string
	Changes      []Change
	Date         string
	Mandatory    bool
	URL          string
	EdSignature  string
	Channel      Channel
}

// rawRelease finds a GitHub release by its exact tag.
func rawRelease(raw []Release, tag string) (Release, bool) {
	if tag == "" {
		return Release{}, false
	}
	for _, release := range raw {
		if release.Tag == tag {
			return release, true
		}
	}
	return Release{}, false
}

func entryTag(entry Entry) string {
	if entry.Version.Tag != "" {
		return entry.Version.Tag
	}
	return entry.Release.Tag
}

// betaEnclosure returns the download URL and signature of the separately installable
// "Omi Beta" build of an entry. A pointer entry does not list that asset, so the underlying
// GitHub release (raw) is consulted. A release that predates the beta identity has none.
func betaEnclosure(entry Entry, raw []Release) (url, signature string, ok bool) {
	url, signature = entry.Release.assetURL(assetBetaSparkleZip), entry.BetaEdSignature
	if url == "" {
		release, found := rawRelease(raw, entryTag(entry))
		if !found {
			return "", "", false
		}
		url = release.assetURL(assetBetaSparkleZip)
		signature = trimPy(ParseKeyValues(release.Body).TextOr("betaEdSignature", ""))
	}
	return url, signature, url != "" && signature != ""
}

// betaDMG returns the URL of the "Omi Beta" installer of an entry, or "".
func betaDMG(entry Entry, raw []Release) string {
	if url := entry.Release.assetURL(assetBetaDMG); url != "" {
		return url
	}
	release, found := rawRelease(raw, entryTag(entry))
	if !found {
		return ""
	}
	return release.assetURL(assetBetaDMG)
}

// NeedsRawReleases reports whether serving the beta identity from these entries requires
// the underlying GitHub release list: some beta entry does not itself list the asset.
func NeedsRawReleases(entries []Entry, asset string) bool {
	for _, entry := range entries {
		if entry.Channel == Beta && entry.Release.assetURL(asset) == "" {
			return true
		}
	}
	return false
}

// BetaSparkleAsset and BetaDMGAsset name the assets NeedsRawReleases is asked about.
const (
	BetaSparkleAsset = assetBetaSparkleZip
	BetaDMGAsset     = assetBetaDMG
)

// AppcastItems selects the feed for one app identity: the newest servable release of that
// identity's channel and nothing else. The stable identity never receives a beta-channel
// build, and the beta identity never receives a stable-identity artifact.
func AppcastItems(entries []Entry, identity Channel, raw []Release) []AppcastItem {
	for _, entry := range entries {
		if entry.Channel != identity {
			continue
		}
		url, signature := entry.Release.assetURL(assetSparkleZip), entry.EdSignature
		if identity == Beta {
			var ok bool
			if url, signature, ok = betaEnclosure(entry, raw); !ok {
				continue
			}
		}
		if url == "" {
			continue
		}
		return []AppcastItem{{
			Version:      entry.Version.Version,
			ShortVersion: entry.Version.Build,
			Changes:      Changes(entry.Changelog, entry.Release.Body),
			Date:         entry.Release.PublishedAt,
			Mandatory:    entry.Mandatory,
			URL:          url,
			EdSignature:  signature,
			Channel:      entry.Channel,
		}}
	}
	return nil
}

func containsAny(text string, words ...string) bool {
	for _, word := range words {
		if strings.Contains(text, word) {
			return true
		}
	}
	return false
}

// Changes turns a release's changelog into typed lines. The metadata changelog wins; with
// none, the bullets under "What's Changed" in the body are used; with neither, one generic
// line.
func Changes(changelog []string, body string) []Change {
	var changes []Change
	for _, item := range changelog {
		item = trimPy(item)
		if item == "" {
			continue
		}
		lower := strings.ToLower(item)
		kind := "feature"
		switch {
		case containsAny(lower, "fix", "fixed", "bug", "issue"):
			kind = "fix"
		case containsAny(lower, "improve", "performance", "optimization"):
			kind = "improvement"
		case containsAny(lower, "breaking", "deprecated"):
			kind = "breaking"
		}
		changes = append(changes, Change{kind, item})
	}
	if len(changes) == 0 {
		changes = whatsChanged(body)
	}
	if len(changes) == 0 {
		changes = []Change{{"feature", "New version available"}}
	}
	return changes
}

func whatsChanged(body string) []Change {
	var changes []Change
	inSection := false
	for line := range strings.SplitSeq(body, "\n") {
		line = trimPy(line)
		if strings.Contains(strings.ToLower(line), "what's changed") {
			inSection = true
			continue
		}
		if !inSection {
			continue
		}
		if strings.HasPrefix(line, "##") || strings.HasPrefix(line, "<!--") {
			break
		}
		if !strings.HasPrefix(line, "*") {
			continue
		}
		message := trimPy(strings.TrimLeft(line, "*"))
		if message == "" || strings.HasPrefix(message, "http") {
			continue
		}
		lower := strings.ToLower(message)
		kind := "feature"
		switch {
		case containsAny(lower, "fix", "fixed", "bug"):
			kind = "fix"
		case containsAny(lower, "improve", "performance"):
			kind = "improvement"
		}
		changes = append(changes, Change{kind, message})
	}
	return changes
}

// xmlText escapes character data; xmlAttr also escapes both quote characters.
func xmlText(s string) string {
	return strings.NewReplacer("&", "&amp;", "<", "&lt;", ">", "&gt;").Replace(s)
}

func xmlAttr(s string) string {
	return strings.NewReplacer("&", "&amp;", "<", "&lt;", ">", "&gt;", `"`, "&quot;", "'", "&apos;").Replace(s)
}

func changesHTML(changes []Change) string {
	if len(changes) == 0 {
		return "<p>Bug fixes and improvements</p>"
	}
	var b strings.Builder
	b.WriteString("<ul>")
	for _, change := range changes {
		icon := "&#8226;"
		switch change.Type {
		case "feature":
			icon = "&#10024;"
		case "fix":
			icon = "&#128027;"
		case "improvement", "":
			icon = "&#9889;"
		case "breaking":
			icon = "&#9888;"
		}
		b.WriteString("<li>" + icon + " " + xmlText(change.Message) + "</li>")
	}
	b.WriteString("</ul>")
	return b.String()
}

// AppcastXML renders a Sparkle 2 feed. A stable item carries no channel element (Sparkle's
// default channel); a beta item says so explicitly. An item without a URL is left out.
func AppcastXML(items []AppcastItem, platform Platform) string {
	lines := []string{
		`<?xml version="1.0" encoding="utf-8"?>`,
		`<rss version="2.0" xmlns:sparkle="http://www.andymatuschak.org/xml-namespaces/sparkle">`,
		`  <channel>`,
		`    <title>Omi Desktop Updates</title>`,
		`    <description>Omi AI Desktop Application</description>`,
		`    <language>en</language>`,
	}
	for _, item := range items {
		if item.URL == "" {
			continue
		}
		lines = append(lines, appcastItemXML(item, platform)...)
	}
	lines = append(lines, `  </channel>`, `</rss>`)
	return strings.Join(lines, "\n")
}

func appcastItemXML(item AppcastItem, platform Platform) []string {
	html := strings.ReplaceAll(changesHTML(item.Changes), "]]>", "]]]]><![CDATA[>")
	enclosure := `      <enclosure url="` + xmlAttr(item.URL) + `" type="application/octet-stream" sparkle:os="` +
		xmlAttr(string(platform)) + `"`
	if signature := trimPy(item.EdSignature); signature != "" {
		enclosure += ` sparkle:edSignature="` + xmlAttr(signature) + `"`
	}
	lines := []string{
		`    <item>`,
		`      <title>Omi ` + xmlText(item.Version) + `</title>`,
		`      <sparkle:version>` + xmlText(item.ShortVersion) + `</sparkle:version>`,
		`      <sparkle:shortVersionString>` + xmlText(item.Version) + `</sparkle:shortVersionString>`,
		`      <description><![CDATA[` + html + `]]></description>`,
		`      <pubDate>` + xmlText(item.Date) + `</pubDate>`,
		enclosure + ` />`,
	}
	if item.Channel == Beta {
		lines = append(lines, `      <sparkle:channel>beta</sparkle:channel>`)
	}
	if item.Mandatory {
		lines = append(lines, `      <sparkle:criticalUpdate />`)
	}
	return append(lines, `    </item>`)
}
