package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"io"
	"io/fs"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"time"

	"github.com/prometheus/client_golang/prometheus"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/sessionstore"
)

const (
	maxAudioListBytes = 1 << 20
	audioListMissing  = "missing"
)

var (
	audioListHeader = regexp.MustCompile(`^# version=1 generated_at=([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?(?:Z|\+00:00)) count=([1-9][0-9]*) body_sha256=([0-9a-f]{64})$`)
	audioListLine   = regexp.MustCompile(`^[ur]:[0-9a-f]{64}$`)
)

type audioList struct {
	path       string
	now        func() time.Time
	lines, age *prometheus.Desc
	refused    *prometheus.CounterVec
}

func newAudioList(reg *prometheus.Registry, path string, now func() time.Time) *audioList {
	l := &audioList{path: path, now: now,
		lines:   prometheus.NewDesc("omi_go_batch_audio_leave_out_lines", "Validated audio leave-out entries, zero on error.", nil, nil),
		age:     prometheus.NewDesc("omi_go_batch_audio_leave_out_age_seconds", "Age of the mounted audio leave-out file.", nil, nil),
		refused: prometheus.NewCounterVec(prometheus.CounterOpts{Name: "omi_go_batch_audio_claim_refused_total", Help: "Playback claims, pages, hand-backs and settlements refused by file validation."}, []string{"reason"}),
	}
	reg.MustRegister(l, l.refused)
	return l
}

// openAudioList returns nil only when no list is mounted and the saver may not claim. A mounted one counts in every mode:
// a save that Python was already handed still asks for its pages and settles here after a switch to off.
func (s *sessionConfig) openAudioList(reg *prometheus.Registry, now func() time.Time) *audioList {
	if !s.pullAudio && s.audioLeaveOutFile == "" {
		return nil
	}
	return newAudioList(reg, s.audioLeaveOutFile, now)
}

func (l *audioList) Describe(ch chan<- *prometheus.Desc) {
	ch <- l.lines
	ch <- l.age
}

// Report the mounted file even when no saver is polling this replica.
func (l *audioList) Collect(ch chan<- prometheus.Metric) {
	list, age, _ := l.read(l.now())
	ch <- prometheus.MustNewConstMetric(l.lines, prometheus.GaugeValue, float64(len(list.Owners)+len(list.Recordings)))
	ch <- prometheus.MustNewConstMetric(l.age, prometheus.GaugeValue, max(0, age.Seconds()))
}

// Open the current Secret projection for every request. Never reuse a previous list.
func (l *audioList) read(now time.Time) (sessionstore.AudioLeaveOut, time.Duration, string) {
	if l == nil {
		return sessionstore.AudioLeaveOut{}, 0, ""
	}
	data, err := readAudioList(l.path)
	if errors.Is(err, fs.ErrNotExist) {
		return sessionstore.AudioLeaveOut{}, 0, audioListMissing
	}
	if err != nil {
		return sessionstore.AudioLeaveOut{}, 0, "unavailable"
	}
	return parseAudioList(data, now)
}

// leaveOut returns the current list. Without a valid one it answers 503, before anything is recorded, and counts why.
// One that isn't there, never installed or removed again, stops nothing while the saver may not claim: phones send audio
// again without it.
func (s sessionHTTP) leaveOut(w http.ResponseWriter) (sessionstore.AudioLeaveOut, bool) {
	list, _, reason := s.audioList.read(s.clock.Now())
	if reason == "" || reason == audioListMissing && !s.pullAudio {
		return list, true
	}
	s.audioList.refused.WithLabelValues(reason).Inc()
	w.Header().Set("X-Omi-Session-Rejection", "leave_out")
	batchComputeError(w, http.StatusServiceUnavailable)
	return list, false
}

func readAudioList(path string) ([]byte, error) {
	f, err := os.OpenInRoot(filepath.Dir(path), filepath.Base(path))
	if err != nil {
		return nil, err
	}
	data, readErr := io.ReadAll(io.LimitReader(f, maxAudioListBytes+1))
	return data, errors.Join(readErr, f.Close())
}

func parseAudioList(data []byte, now time.Time) (sessionstore.AudioLeaveOut, time.Duration, string) {
	var empty sessionstore.AudioLeaveOut
	header, rest, ok := bytes.Cut(data, []byte("\n"))
	if !ok || len(data) > maxAudioListBytes {
		return empty, 0, "format"
	}
	fields := audioListHeader.FindSubmatch(header)
	if fields == nil {
		return empty, 0, "format"
	}
	generated, err := time.Parse(time.RFC3339Nano, string(fields[1]))
	if err != nil {
		return empty, 0, "format"
	}
	age := now.Sub(generated)
	if age < -5*time.Minute || age > 36*time.Hour {
		return empty, age, "time"
	}
	count, err := strconv.Atoi(string(fields[2]))
	rest = bytes.TrimSuffix(rest, []byte("\n"))
	if err != nil || !bytes.HasSuffix(rest, []byte("\nEND")) || count > maxAudioListBytes/67 || len(rest)-3 != count*67 {
		return empty, age, "format"
	}
	body := rest[:len(rest)-3]
	sum := sha256.Sum256(body)
	if hex.EncodeToString(sum[:]) != string(fields[3]) {
		return empty, age, "checksum"
	}
	var list sessionstore.AudioLeaveOut
	seen := make(map[string]bool)
	for line := range bytes.Lines(body) {
		key := string(bytes.TrimSuffix(line, []byte("\n")))
		if !audioListLine.MatchString(key) || seen[key] {
			return empty, age, "format"
		}
		seen[key] = true
		digest, decodeErr := hex.DecodeString(key[2:])
		if decodeErr != nil {
			return empty, age, "format"
		}
		if key[0] == 'u' {
			list.Owners = append(list.Owners, digest)
		} else {
			list.Recordings = append(list.Recordings, digest)
		}
	}
	if len(seen) != count {
		return empty, age, "format"
	}
	return list, age, ""
}
