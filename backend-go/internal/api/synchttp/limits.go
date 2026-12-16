package synchttp

import (
	"encoding/binary"
	"regexp"
	"slices"
	"strconv"
	"strings"
)

type budget struct {
	raw, audio, frames int
	seconds            float64
}

// WALFormat is the filename contract shared by the budget probe and decoder.
// A positive samples count denotes Opus, zero with a valid rate denotes PCM.
func WALFormat(name string) (rate, width, samples int) {
	if strings.Contains(name, "_pcm8_") || strings.Contains(name, "_pcm16_") {
		rate, width = 16000, 2
		if strings.Contains(name, "_pcm8_") {
			rate, width = 8000, 1
		}
		if m := regexp.MustCompile(`_pcm(?:8|16)_([0-9]+)_`).FindStringSubmatch(name); m != nil {
			rate = number(m[1])
		}
		return rate, width, 0
	}
	samples = 160
	if m := regexp.MustCompile(`_fs([0-9]+)`).FindStringSubmatch(name); m != nil {
		samples = number(m[1])
	}
	if !slices.Contains([]int{40, 80, 160, 320, 640, 960, 1280, 1920}, samples) {
		return 0, 0, 0
	}
	return 16000, 2, samples
}

// Count a complete length prefix even when its body is torn. The decoder
// retains the usable prefix and stops at the first malformed frame.
func (b *budget) add(f clip) bool {
	rate, width, opus := WALFormat(f.Name)
	b.raw += len(f.data)
	if rate < 8000 || rate > 48000 || b.raw > 64<<20 {
		return false
	}
	data := f.data
	for len(data) >= 4 {
		n := int(binary.LittleEndian.Uint32(data))
		data = data[4:]
		if n == 0 || n > 65536 || opus == 0 && n%width != 0 {
			break
		}
		b.frames++
		samples := opus
		if opus == 0 {
			samples = n / width
			b.audio += max(n, (samples*32000+rate-1)/rate)
		} else {
			b.audio += samples * 2
		}
		b.seconds += float64(samples) / float64(rate)
		if b.frames > 360000 || b.audio > 64<<20 || b.seconds > 3600 {
			return false
		}
		if n > len(data) {
			break
		}
		data = data[n:]
	}
	return true
}

func withinBounds(files []clip) bool {
	if len(files) > 20 {
		return false
	}
	var b budget
	for _, f := range files {
		if !b.add(f) {
			return false
		}
	}
	return true
}

func validate(files []clip, b *Batch, now float64, trusted bool) output {
	var earliest, latest = now, 0.0
	var early, invalidTime, badName bool
	seen := map[string]bool{}
	for i, f := range files {
		if seen[f.Name] || strings.ContainsAny(f.Name, "/\\\x00") || !strings.HasSuffix(f.Name, ".bin") || !strings.Contains(f.Name, "_") {
			badName = true
		}
		seen[f.Name] = true
		stamp, ok := timestamp(f.Name)
		files[i].Timestamp = stamp
		files[i].Size = len(f.data)
		files[i].SHA256 = digest(f.data)
		if !ok || stamp > now+600 {
			invalidTime = true
		}
		if stamp < 1704067200 {
			early = true
		} else {
			earliest = min(earliest, stamp)
		}
		latest = max(latest, stamp)
	}
	b.Lane = "backfill"
	if trusted && !early && !invalidTime && int(now-earliest) <= 21600 {
		b.Lane = "fresh"
	}
	if b.Lane == "backfill" && !withinBounds(files) {
		return detail(413, "Historical sync batch exceeds safe processing limits; retain audio and upload smaller batches")
	}
	if !invalidTime && int(now-earliest) > 30*86400 && b.Repair == "" {
		return reply(422, fields{"code": "backfill_lookback_exceeded", "detail": "Recording is older than the automatic recovery window; local audio was not consumed", "lane": "backfill"})
	}
	if badName {
		return coded(400, "invalid_file", "Invalid sync file format")
	}
	if invalidTime {
		return coded(400, "invalid_capture_time", "Invalid sync file format: invalid timestamp")
	}
	adjust(b, latest, now, early)
	return output{}
}

func number(s string) int {
	n, e := strconv.Atoi(s)
	if e != nil {
		return 0
	}
	return n
}

func adjust(b *Batch, latest, now float64, early bool) {
	if b.Start != nil && b.End != nil {
		offset := max(0.0, latest-now)
		*b.End = min(*b.End, latest+60) - offset
		*b.Start -= offset
		if early {
			b.Start, b.End = nil, nil
		}
	}
}
