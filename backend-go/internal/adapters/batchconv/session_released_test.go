package batchconv

import (
	"encoding/json"
	"testing"
	"time"

	"github.com/BasedHardware/omi/backend-go/internal/platform/clock"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

func (b *v3Bench) words(t *testing.T, at float64, text string, revision int64, accepted *time.Time) session.Chunk {
	t.Helper()
	c := sessionResult(b.row, at, text)
	c.ResultRevision = revision
	if accepted != nil {
		raw, err := json.Marshal(session.Metadata{HoldContent: "held", HoldAcceptedAt: accepted})
		if err != nil {
			t.Fatal(err)
		}
		c.Metadata = raw
	}
	return c
}

func (b *v3Bench) publish(t *testing.T, revision, at int64, chunks ...session.Chunk) map[string]any {
	t.Helper()
	b.row.Revision, b.writer.Clock = revision, clock.Fixed{T: time.Unix(at, 0)}
	b.flush(t, chunks...)
	return b.fields(t, b.row.ConversationID)
}

// released reports whether the builder may take the newest words for released ones.
func released(row map[string]any) bool {
	return row["v3_released_words_landed_at"] != nil && row["v3_released_words_landed_at"] == row["v3_speech_landed_at"]
}

func TestReleasedWordsCarryWhenTheServerAcceptedTheAudio(t *testing.T) {
	first, second, phone := time.Unix(150, 0).UTC(), time.Unix(160, 0).UTC(), time.Unix(1000, 0).UTC()
	for name, tc := range map[string]struct {
		settled bool // the builder took the first words before the next ones landed
		before  *time.Time
		next    *time.Time
		want    *time.Time
	}{
		"released only":                          {settled: true, before: &first, next: &second, want: &second},
		"two releases in one builder pass":       {before: &second, next: &first, want: &second},
		"older release after a newer one":        {settled: true, before: &second, next: &first, want: &second},
		"released onto settled phone words":      {settled: true, next: &first, want: &phone},
		"phone words the builder has not taken":  {next: &first, want: &phone},
		"phone words after released ones":        {settled: true, before: &first},
		"phone words join released ones unbuilt": {before: &first},
	} {
		t.Run(name, func(t *testing.T) {
			b := openV3(t)
			b.initialize(t)
			one := b.words(t, 100, "one", 1, tc.before)
			got := b.publish(t, 1, 1000, one)
			if released(got) != (tc.before != nil) || got["v3_pending"] != true {
				t.Fatalf("first words: %v", got)
			}
			if tc.settled {
				got["v3_pending"], got["v3_pending_since"] = false, nil
				b.set(t, b.row.ConversationID, got)
			}
			got = b.publish(t, 2, 2000, one, b.words(t, 102, "two", 2, tc.next))
			if got["v3_speech_landed_at"] != time.Unix(2000, 0).UTC() || released(got) != (tc.want != nil) {
				t.Fatalf("next words: %v", got)
			}
			if tc.want != nil && got["v3_held_audio_accepted_at"] != *tc.want {
				t.Fatalf("accepted at %v, want %v", got["v3_held_audio_accepted_at"], tc.want)
			}
		})
	}
}

func TestTheNewestOfAllWordsDatesARelease(t *testing.T) {
	first, second := time.Unix(150, 0).UTC(), time.Unix(160, 0).UTC()
	t.Run("two held files in one write", func(t *testing.T) {
		b := openV3(t)
		b.initialize(t)
		got := b.publish(t, 1, 1000, b.words(t, 100, "one", 1, &second), b.words(t, 102, "two", 1, &first))
		if !released(got) || got["v3_held_audio_accepted_at"] != second {
			t.Fatalf("row: %v", got)
		}
	})
	for _, settled := range []bool{true, false} {
		t.Run("phone words between two releases", func(t *testing.T) {
			b := openV3(t)
			b.initialize(t)
			one, two, three := b.words(t, 100, "one", 1, &first), b.words(t, 102, "two", 2, nil), b.words(t, 104, "three", 3, &second)
			b.publish(t, 1, 1000, one)
			got := b.publish(t, 2, 2000, one, two)
			if settled {
				got["v3_pending"], got["v3_pending_since"] = false, nil
				b.set(t, b.row.ConversationID, got)
			}
			got = b.publish(t, 3, 3000, one, two, three)
			if !released(got) || got["v3_held_audio_accepted_at"] != time.Unix(2000, 0).UTC() {
				t.Fatalf("row: %v", got)
			}
			got = b.publish(t, 4, 4000, one, two, three, b.words(t, 106, "four", 4, &second))
			if !released(got) || got["v3_held_audio_accepted_at"] != time.Unix(2000, 0).UTC() {
				t.Fatalf("a second release forgot the phone words: %v", got)
			}
		})
	}
}

// Workerd parks an upload until its owner pays. It never was a held file, but the server had it all the time.
func TestAnUploadThatWaitedHereIsReleasedToo(t *testing.T) {
	day := int64(serverLate / time.Second)
	landed := 10 * day
	for name, tc := range map[string]struct {
		received int64
		kind     session.Kind
		want     bool
	}{
		"parked for days":         {received: landed - 5*day, want: true},
		"over a day":              {received: landed - day - 1, want: true},
		"just a day":              {received: landed - day},
		"a phone back online":     {received: landed - 60},
		"no time":                 {},
		"a recording made live":   {received: landed - 5*day, kind: session.NativeRecord},
		"a kind nobody has named": {received: landed - 5*day, kind: "other"},
	} {
		t.Run(name, func(t *testing.T) {
			b := openV3(t)
			b.initialize(t)
			c := b.words(t, 100, "one", 1, nil)
			c.Kind = tc.kind
			if tc.received != 0 {
				c.ReceivedAt = time.Unix(tc.received, 0).UTC()
			}
			got := b.publish(t, 1, landed, c)
			if released(got) != tc.want || tc.want && got["v3_held_audio_accepted_at"] != c.ReceivedAt {
				t.Fatalf("row: %v", got)
			}
		})
	}
}

func TestReleasedWordsAreNotClaimedForOtherAudio(t *testing.T) {
	accepted := time.Unix(150, 0).UTC()
	unknown := func(c session.Chunk) session.Chunk {
		c.Metadata = []byte(`{"hold_content":"held"}`)
		return c
	}
	b := openV3(t)
	b.initialize(t)
	held := b.words(t, 100, "one", 1, &accepted)
	for name, chunks := range map[string][]session.Chunk{
		"phone words in the same write":  {held, b.words(t, 102, "two", 1, nil)},
		"result of an unknown revision":  {held, b.words(t, 102, "two", 0, nil)},
		"held audio without its time":    {unknown(held)},
		"held audio, one without a time": {held, unknown(b.words(t, 102, "two", 1, nil))},
	} {
		t.Run(name, func(t *testing.T) {
			b := openV3(t)
			b.initialize(t)
			if got := b.publish(t, 1, 1000, chunks...); released(got) || got["v3_pending"] != true {
				t.Fatalf("row: %v", got)
			}
		})
	}
	t.Run("a row outside v3", func(t *testing.T) {
		b := openV3(t)
		b.row.Metadata.V3 = false
		b.initialize(t)
		if got := b.publish(t, 1, 1000, held); got["v3_released_words_landed_at"] != nil || got["v3_held_audio_accepted_at"] != nil {
			t.Fatalf("row: %v", got)
		}
	})
}

func TestReleasedWordsOnALiveRecording(t *testing.T) {
	accepted := time.Unix(150, 0).UTC()
	b := openV3(t)
	b.set(t, "live", liveRecording(100))
	if target := b.initialize(t); target.ID != "live" {
		t.Fatalf("target: %+v", target)
	}
	if got := b.publish(t, 1, 1000, b.words(t, 100, "one", 1, &accepted)); !released(got) || got["v3_held_audio_accepted_at"] != accepted {
		t.Fatalf("row: %v", got)
	}
}

func TestPhoneWordsAtSameClockAsReleasedWords(t *testing.T) {
	b := openV3(t)
	b.initialize(t)
	accepted := time.Unix(150, 0).UTC()
	held := b.words(t, 100, "held", 1, &accepted)
	if !released(b.publish(t, 1, 100000, held)) {
		t.Fatal("missing release")
	}
	got := b.publish(t, 2, 100000, held, b.words(t, 102, "fresh", 2, nil))
	if released(got) {
		t.Fatal("fresh phone words still marked as released")
	}
}
