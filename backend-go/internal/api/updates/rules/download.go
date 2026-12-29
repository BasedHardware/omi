package rules

import "slices"

// Download is the installer a landing page offers.
type Download struct {
	URL     string
	Version string
	// Served is the channel the installer came from; it differs from the requested channel
	// only where a route is allowed to fall back.
	Served Channel
}

// DownloadOutcome says what a download route found. The set is closed.
type DownloadOutcome uint8

// The download outcomes.
const (
	DownloadFound DownloadOutcome = iota + 1
	// DownloadNoLive means the platform has no live release in any channel.
	DownloadNoLive
	// DownloadNoInstaller means the channel has no release with the required installer.
	DownloadNoInstaller
)

// DownloadOutcomes lists every DownloadOutcome value.
func DownloadOutcomes() []DownloadOutcome {
	return []DownloadOutcome{DownloadFound, DownloadNoLive, DownloadNoInstaller}
}

// EffectiveIdentity resolves the identity and channel of a download request. A request
// that names only a channel asks for that channel's identity, so the public beta link
// serves the beta-identity installer; asking for the beta identity always means the beta
// channel. An empty identity means the request did not send one.
func EffectiveIdentity(channel, identity Channel) (Channel, Channel) {
	if identity == "" {
		identity = channel
	}
	if identity == Beta {
		channel = Beta
	}
	return channel, identity
}

func pickInstaller(entries []Entry, platform Platform, channel Channel) (Download, bool) {
	for _, entry := range entries {
		if entry.Channel != channel {
			continue
		}
		if url := InstallerURL(entry.Release, platform); url != "" {
			return Download{URL: url, Version: entry.Version.Version, Served: channel}, true
		}
	}
	return Download{}, false
}

// LatestDownload picks the installer for one channel, strictly: an empty channel is an
// answer, not a reason to serve the other one. The beta identity on macOS serves only the
// side-by-side "Omi Beta" installer; falling back to omi.dmg would install the stable
// identity from a "get Beta" link.
func LatestDownload(entries []Entry, platform Platform, channel, identity Channel, raw []Release) (Download, DownloadOutcome) {
	channel, identity = EffectiveIdentity(channel, identity)
	if len(entries) == 0 {
		return Download{}, DownloadNoLive
	}
	if identity == Beta && platform == MacOS {
		for _, entry := range entries {
			if entry.Channel != channel {
				continue
			}
			if url := betaDMG(entry, raw); url != "" {
				return Download{URL: url, Version: entry.Version.Version, Served: channel}, DownloadFound
			}
		}
		return Download{}, DownloadNoInstaller
	}
	if download, ok := pickInstaller(entries, platform, channel); ok {
		return download, DownloadFound
	}
	return Download{}, DownloadNoInstaller
}

// Windows tags have a numeric version core. Build metadata does not change
// precedence, and a tie keeps the requested beta.
func newerWindowsVersion(stable, beta string) bool {
	s, stableOK := ParseFirmwareVersion(stable)
	b, betaOK := ParseFirmwareVersion(beta)
	return stableOK && betaOK && s.Compare(b) > 0
}

// WindowsDownload serves the newer channel to beta users. A public stable
// link uses beta only when there is no stable installer.
func WindowsDownload(entries []Entry, channel Channel) (Download, DownloadOutcome) {
	if len(entries) == 0 {
		return Download{}, DownloadNoLive
	}
	stable, hasStable := pickInstaller(entries, Windows, Stable)
	if channel == Stable && hasStable {
		return stable, DownloadFound
	}
	beta, hasBeta := pickInstaller(entries, Windows, Beta)
	if hasStable && (!hasBeta || newerWindowsVersion(stable.Version, beta.Version)) {
		return stable, DownloadFound
	}
	if hasBeta {
		return beta, DownloadFound
	}
	return Download{}, DownloadNoInstaller
}

// WindowsNotice announces a missing channel. An older beta is still published.
func WindowsNotice(requested, served Channel, entries []Entry) string {
	if requested == served || (requested == Beta && slices.ContainsFunc(entries, func(e Entry) bool {
		return e.Channel == Beta
	})) {
		return ""
	}
	return "No " + string(requested) + " build is published right now &mdash; serving the latest " +
		string(served) + " release instead."
}

// Feed is the electron-updater feed selected for a Windows client.
type Feed struct {
	Requested Channel
	Served    Channel
	Version   string
	URL       string
}

func pickFeed(entries []Entry, channel Channel) (Feed, bool) {
	for _, entry := range entries {
		if entry.Channel != channel {
			continue
		}
		if url := WindowsFeedURL(entry.Release); url != "" {
			return Feed{Served: channel, Version: entry.Version.Version, URL: url}, true
		}
	}
	return Feed{}, false
}

// WindowsFeed picks the update feed for a channel. Stable never falls through to beta. Beta
// uses stable when its feed is newer or no beta feed is available.
func WindowsFeed(entries []Entry, channel Channel) (Feed, bool) {
	feed, ok := pickFeed(entries, channel)
	if channel == Beta {
		stable, found := pickFeed(entries, Stable)
		if found && (!ok || newerWindowsVersion(stable.Version, feed.Version)) {
			feed, ok = stable, true
		}
	}
	feed.Requested = channel
	return feed, ok
}
