package updates

import (
	"context"
	"errors"

	"github.com/BasedHardware/omi/backend-go/internal/api/updates/rules"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
)

// live is the live desktop releases of one platform, and whether the legacy GitHub list was
// needed and could not be read.
type live struct {
	entries []rules.Entry
	// raw is the desktop release list, loaded when it was needed.
	raw       []rules.Release
	rawLoaded bool
	// unknown is true when some channel's answer rests on a list that could not be read. A
	// "nothing" answer is then not known to be true.
	unknown bool
}

// loadRaw loads the desktop release list once per request.
func (u unit) loadRaw(ctx context.Context, call apix.Call, l *live) error {
	if l.rawLoaded || l.unknown {
		return nil
	}
	list, err := u.ports.Releases.Load(ctx, call, FeedDesktop)
	if errors.Is(err, ErrReleasesUnavailable) {
		l.unknown = true
		return nil
	}
	if err != nil {
		return err
	}
	l.raw, l.rawLoaded = list.Releases, true
	return nil
}

// liveReleases resolves what is live for a platform: channel pointers for macOS, and the
// newest legacy release of a channel that has no pointer. Stable never falls through to
// beta. With the rollback mode set, only the legacy scan is used.
func (u unit) liveReleases(ctx context.Context, call apix.Call, platform rules.Platform) (*live, error) {
	l := &live{}
	if u.ports.Mode == PointersLegacy {
		if err := u.loadRaw(ctx, call, l); err != nil {
			return nil, err
		}
		l.entries = rules.ForcedLegacy(rules.LegacyEntries(l.raw, platform))
		return l, nil
	}
	var pointers []rules.Entry
	var missing []rules.Channel
	for _, channel := range rules.Channels() {
		if platform != rules.MacOS {
			// Pointers exist for macOS only.
			missing = append(missing, channel)
			continue
		}
		lookup := u.ports.Pointers.Resolve(ctx, call, channel)
		if !lookup.Found {
			missing = append(missing, channel)
			continue
		}
		pointers = append(pointers, rules.PointerEntry(lookup.Release, channel, lookup.Source))
	}
	var legacy []rules.Entry
	if len(missing) > 0 {
		if err := u.loadRaw(ctx, call, l); err != nil {
			return nil, err
		}
		legacy = rules.LegacyEntries(l.raw, platform)
	}
	l.entries = rules.ResolveLive(pointers, missing, legacy)
	return l, nil
}

// betaAssets loads the raw release list when serving the beta identity needs an asset the
// live entry does not itself list.
func (u unit) betaAssets(ctx context.Context, call apix.Call, l *live, asset string) error {
	if !rules.NeedsRawReleases(l.entries, asset) {
		return nil
	}
	return u.loadRaw(ctx, call, l)
}

// nothing is the answer for "there is none": the Python 404, unless the answer rests on a
// list that could not be read, in which case the client is told to ask again.
func (l *live) nothing(reason apix.Reason, detail string) *apix.Error {
	if l.unknown {
		return unavailable()
	}
	return notFound(reason, detail)
}

type desktopRequest struct {
	platform rules.Platform
	channel  rules.Channel
	// identity is the app identity asked for; "" when the request named none.
	identity rules.Channel
}

func decodeAppcast(in apix.Input) (desktopRequest, *apix.Error) {
	q := query{in: in}
	req := desktopRequest{
		platform: rules.Platform(q.oneOf("platform", "macos", "macos", "windows", "linux")),
		identity: rules.Channel(q.oneOf("identity", "stable", "stable", "beta")),
	}
	return req, q.refused()
}

// page is a response that is not JSON.
type page struct {
	contentType  string
	cacheControl string
	body         string
}

func encodePage(p page) apix.Output {
	header := map[string]string{"Content-Type": p.contentType}
	if p.cacheControl != "" {
		header["Cache-Control"] = p.cacheControl
	}
	body := []byte(p.body)
	return apix.Output{Header: header, Stream: func(_ context.Context, w apix.StreamWriter) error {
		_, err := w.Write(body)
		return err
	}}
}

const (
	contentXML  = "application/xml"
	contentHTML = "text/html; charset=utf-8"
)

// appcast serves the Sparkle feed of one app identity.
func (u unit) appcast(ctx context.Context, call apix.Call, req desktopRequest) (page, error) {
	l, err := u.liveReleases(ctx, call, req.platform)
	if err != nil {
		return page{}, err
	}
	if len(l.entries) == 0 {
		return page{}, l.nothing(ReasonNoLiveRelease, "No desktop releases found for platform: "+string(req.platform))
	}
	if req.identity == rules.Beta {
		if err := u.betaAssets(ctx, call, l, rules.BetaSparkleAsset); err != nil {
			return page{}, err
		}
	}
	items := rules.AppcastItems(l.entries, req.identity, l.raw)
	if len(items) == 0 && l.unknown {
		// An empty feed tells Sparkle "you are current". That is not known here.
		return page{}, unavailable()
	}
	return page{contentType: contentXML, cacheControl: "max-age=300", body: rules.AppcastXML(items, req.platform)}, nil
}

func decodeDownloadLatest(in apix.Input) (desktopRequest, *apix.Error) {
	q := query{in: in}
	req := desktopRequest{
		platform: rules.Platform(q.oneOf("platform", "macos", "macos", "windows", "linux")),
		channel:  rules.Channel(q.oneOf("channel", "stable", "stable", "beta")),
	}
	if _, named := q.last("identity"); named {
		req.identity = rules.Channel(q.oneOf("identity", "stable", "stable", "beta"))
	}
	return req, q.refused()
}

func decodeDownloadBeta(in apix.Input) (desktopRequest, *apix.Error) {
	q := query{in: in}
	req := desktopRequest{
		platform: rules.Platform(q.oneOf("platform", "macos", "macos", "windows", "linux")),
		channel:  rules.Beta, identity: rules.Beta,
	}
	return req, q.refused()
}

// download serves the installer landing page of one channel; the channel is strict.
func (u unit) download(ctx context.Context, call apix.Call, req desktopRequest) (page, error) {
	l, err := u.liveReleases(ctx, call, req.platform)
	if err != nil {
		return page{}, err
	}
	channel, identity := rules.EffectiveIdentity(req.channel, req.identity)
	if identity == rules.Beta && req.platform == rules.MacOS {
		if err := u.betaAssets(ctx, call, l, rules.BetaDMGAsset); err != nil {
			return page{}, err
		}
	}
	found, outcome := rules.LatestDownload(l.entries, req.platform, req.channel, req.identity, l.raw)
	return u.landing(l, found, outcome, req.platform, channel, "")
}

func (u unit) landing(l *live, found rules.Download, outcome rules.DownloadOutcome, platform rules.Platform, requested rules.Channel, notice string) (page, error) {
	switch outcome {
	case rules.DownloadFound:
		return page{contentType: contentHTML, body: rules.DownloadLanding(found, platform, notice)}, nil
	case rules.DownloadNoLive:
		return page{}, l.nothing(ReasonNoLiveRelease, "No live desktop releases found for platform: "+string(platform))
	case rules.DownloadNoInstaller:
	}
	return page{}, l.nothing(ReasonNoInstaller, "No installer found for platform "+string(platform)+", channel: "+string(requested))
}

func decodeWindows(in apix.Input) (desktopRequest, *apix.Error) {
	q := query{in: in}
	req := desktopRequest{platform: rules.Windows, channel: rules.Channel(q.oneOf("channel", "stable", "stable", "beta"))}
	return req, q.refused()
}

// downloadWindows serves the Windows landing page; an empty channel falls back to the other
// one, and the page says which was served.
func (u unit) downloadWindows(ctx context.Context, call apix.Call, req desktopRequest) (page, error) {
	l, err := u.liveReleases(ctx, call, rules.Windows)
	if err != nil {
		return page{}, err
	}
	found, outcome := rules.WindowsDownload(l.entries, req.channel)
	return u.landing(l, found, outcome, rules.Windows, req.channel, rules.WindowsNotice(req.channel, found.Served))
}

// feedWire is DesktopWindowsUpdateFeedResponse.
type feedWire struct {
	Requested string `json:"requested_channel"`
	Served    string `json:"served_channel"`
	Version   string `json:"version"`
	FeedURL   string `json:"feed_url"`
}

// windowsFeed names the electron-updater feed of a channel. Stable never falls through to
// beta; beta may fall back to stable.
func (u unit) windowsFeed(ctx context.Context, call apix.Call, req desktopRequest) (rules.Feed, error) {
	l, err := u.liveReleases(ctx, call, rules.Windows)
	if err != nil {
		return rules.Feed{}, err
	}
	feed, ok := rules.WindowsFeed(l.entries, req.channel)
	if !ok {
		refusal := l.nothing(ReasonNoFeed, "No Windows update feed found for channel: "+string(req.channel))
		if refusal.Header == nil {
			refusal.Header = map[string]string{}
		}
		refusal.Header["Cache-Control"] = "no-store"
		return rules.Feed{}, refusal
	}
	return feed, nil
}

func encodeFeed(feed rules.Feed) apix.Output {
	return apix.Output{
		Header: map[string]string{"Cache-Control": "no-store"},
		Body: feedWire{
			Requested: string(feed.Requested), Served: string(feed.Served), Version: feed.Version, FeedURL: feed.URL,
		},
	}
}
