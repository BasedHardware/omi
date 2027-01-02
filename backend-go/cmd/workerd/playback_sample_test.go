package main

import (
	"strings"
	"testing"
	"time"

	"github.com/prometheus/client_golang/prometheus"
)

func TestPlaybackSample(t *testing.T) {
	t.Parallel()
	f := newSessionAudioFixture(t)
	f.now = time.Date(2026, 12, 28, 12, 0, 0, 0, time.UTC)
	for _, id := range []string{"unmarked", "marked", "saved", "erased", "expired", "unpublished", "old", "before"} {
		f.seed("owner", id, id, 2)
	}
	f.exec("UPDATE sessions SET last_result_at=$1", f.now)
	f.exec("UPDATE session_chunks SET settled_at='2026-12-23 04:29:00Z'")
	f.exec("UPDATE session_chunks SET settled_at='2026-12-23 04:28:59.999999Z' WHERE session_id='before'")
	f.exec("UPDATE sessions SET last_result_at=$1 WHERE session_id='old'", f.now.AddDate(0, 0, -15))
	f.exec("UPDATE sessions SET audio_retry_at=$1 WHERE session_id='marked'", f.now)
	f.exec("UPDATE session_chunks SET object_generation=$1", f.now.AddDate(0, 0, -12).UnixMicro())
	f.exec("UPDATE session_chunks SET audio_state='saved' WHERE session_id='saved'")
	f.exec("UPDATE session_chunks SET staging_purge_at=$1 WHERE session_id='erased'", f.now)
	f.exec("UPDATE session_chunks SET object_generation=$1 WHERE session_id='expired'", f.now.AddDate(0, 0, -14).UnixMicro())
	f.exec("UPDATE session_chunks SET result_revision=4 WHERE session_id='unpublished'")
	// While storage is off nothing can be saved, so neither gauge may alert on it.
	f.seed("private-off", "off", "off", 2)
	f.exec("UPDATE sessions SET last_result_at=$1 WHERE uid='private-off'", f.now)
	f.exec("UPDATE session_chunks SET settled_at='2026-12-23 04:29:00Z',object_generation=$1 WHERE uid='private-off'", f.now.AddDate(0, 0, -12).UnixMicro())
	f.exec("INSERT INTO session_owner_privacy(uid,revision,generation,memo_token,refused,deleting,purge_staging) VALUES ('private-off',$1,2,'',false,false,true)", f.now)
	dsn := f.pool.Config().ConnString()
	lead, other := newAgeCollector(f.s, &leader{dsn: dsn}, 3), newAgeCollector(f.s, &leader{dsn: dsn}, 3)
	defer lead.leader.Close(t.Context())
	defer other.leader.Close(t.Context())
	lead.now = func() time.Time { return f.now }
	for _, c := range []*ageCollector{lead, other} {
		if err := c.refreshPlayback(t.Context()); err != nil {
			t.Fatal(err)
		}
	}
	scrapeSample := func(c *ageCollector) string {
		r := prometheus.NewRegistry()
		r.MustRegister(c)
		return scrape(t, metricsHandler(r))
	}
	if got := scrapeSample(other); strings.Contains(got, "omi_go_batch_session_audio_") {
		t.Fatal("follower emitted sample")
	}
	body := scrapeSample(lead)
	for _, suffix := range []string{"unmarked 1", "expiring 6", "pull_waiting 0", "copy_not_kept 2"} {
		if !strings.Contains(body, "omi_go_batch_session_audio_"+suffix) {
			t.Fatal(body)
		}
	}
	f.s.AudioPull = true
	if err := lead.refreshPlayback(t.Context()); err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(scrapeSample(lead), "omi_go_batch_session_audio_pull_waiting 2") {
		t.Fatal("missing pull demand")
	}
	f.now = f.now.Add(2*playbackInterval + time.Second)
	stale := scrapeSample(lead)
	if strings.Contains(stale, "omi_go_batch_session_audio_unmarked") || !strings.Contains(stale, "omi_go_batch_session_audio_sample_age_seconds 1801") {
		t.Fatal(stale)
	}
	// A leader whose first sample never completes shows its age too.
	stuck := newAgeCollector(f.s, lead.leader, 3)
	stuck.now = func() time.Time { return f.now }
	stuck.playback.idle = f.now
	f.now = f.now.Add(time.Hour)
	if got := scrapeSample(stuck); !strings.Contains(got, "omi_go_batch_session_audio_sample_age_seconds 3600") {
		t.Fatal(got)
	}
}
