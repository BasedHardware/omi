package playbackwire

// PlaybackSettings are shared by the HTTP readers and the merge worker.
type PlaybackSettings struct {
	raw, demand, cache, aac bool
	percent                 float64
	attempts                int
}

// PlaybackModes reads playback flags without requiring a worker deployment.
func PlaybackModes(get func(string) string) (demand, cache bool) {
	settings := readPlayback(get, 0, 0)
	return settings.demand, settings.cache
}

// OnDemand selects on-demand playback generation.
func (s PlaybackSettings) OnDemand() bool { return s.demand }

// RegionalCache enables routing to the regional artifact cache.
func (s PlaybackSettings) RegionalCache() bool { return s.cache }

// ReadArchive allows the worker to read raw capture packs.
func (s PlaybackSettings) ReadArchive() bool { return s.raw }

// AAC allows the worker to decode AAC packs.
func (s PlaybackSettings) AAC() bool { return s.aac }

// MaxAttempts bounds task retries for the worker.
func (s PlaybackSettings) MaxAttempts() int { return s.attempts }

// CachePercent is the regional artifact cohort percentage.
func (s PlaybackSettings) CachePercent() float64 { return s.percent }
