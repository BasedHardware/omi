//go:build seqsearch

// Package time is added to the standard package of that name by run.sh, in the test binary
// only. Now then reads a virtual clock that jumps when a Tick says so and creeps between.
// Timers still run on real time, so a four-second budget stays four real seconds.
package time

import "sync/atomic"

// SeqRate is how many real seconds pass in one virtual second between ticks.
const SeqRate = 20

var (
	seqReal   = realNow()
	seqOffset atomic.Int64 // from seqReal to virtual time, ticks included
	seqOn     atomic.Bool
)

// Now returns the virtual time once SeqSet was called.
func Now() Time {
	now := realNow()
	if !seqOn.Load() {
		return now
	}
	return seqReal.Add(Duration(seqOffset.Load()) + now.Sub(seqReal)/SeqRate)
}

// SeqReal is the real time.
func SeqReal() Time { return realNow() }

// SeqSet moves the virtual clock to t.
func SeqSet(t Time) {
	now := realNow()
	seqOffset.Store(int64(t.Sub(seqReal.Round(0)) - now.Sub(seqReal)/SeqRate))
	seqOn.Store(true)
}

// SeqSQL is what a database on this machine needs to compute the same clock: the real
// origin and the virtual time there, both in Unix microseconds.
func SeqSQL() (origin, virtual int64) {
	return seqReal.UnixMicro(), seqReal.UnixMicro() + seqOffset.Load()/1000
}
