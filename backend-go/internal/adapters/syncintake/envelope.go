package syncintake

import (
	"context"
	"encoding/binary"
	"math"
	"math/cmplx"

	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// record_wal_settle v2: 10 ms hops, 100 ms speech windows, and one
// offset per unit. Missing record hops never become silence or evidence.
const hop = 160
const pad = 30

type feature struct {
	level float64
	bands [10]float64
	known bool
}
type spectrum struct {
	taper [320]float64
	roots [320]complex128
	bank  [81][10]float64
}

func newSpectrum() *spectrum {
	var s spectrum
	for i := range s.taper {
		s.taper[i] = (1 - math.Cos(2*math.Pi*float64(i)/319)) / 2
		s.roots[i] = cmplx.Rect(1, -2*math.Pi*float64(i)/320)
	}
	edge := func(i int) float64 { return 800*math.Pow(4700.0/800, float64(i)/11) - 700 }
	for i := range s.bank {
		hz := float64(i * 50)
		for k := range s.bank[i] {
			lo, mid, hi := edge(k), edge(k+1), edge(k+2)
			s.bank[i][k] = max(0, min((hz-lo)/(mid-lo), (hi-hz)/(hi-mid)))
		}
	}
	return &s
}

func sample(p []byte) float64 {
	v := int(binary.LittleEndian.Uint16(p))
	if v >= 32768 {
		v -= 65536
	}
	return float64(v)
}

func level(p []byte) float64 {
	var energy float64
	for i := 0; i < len(p); i += 2 {
		x := sample(p[i:])
		energy += x * x
	}
	return max(-120, 10*math.Log10(energy/float64(len(p)/2)/(32768*32768)))
}

// A 320-point Hann transform split into five 64-point radix-2 FFTs.
// Only the 0..4 kHz bins contribute to the ten triangular mel filters.
func (s *spectrum) bands(p []byte) [10]float64 {
	var parts [5][64]complex128
	for i := 0; i < min(len(p)/2, 320); i++ {
		n := i / 5
		rev := 0
		for range 6 {
			rev = rev*2 + n%2
			n /= 2
		}
		parts[i%5][rev] = complex(sample(p[2*i:])*s.taper[i], 0)
	}
	for k := range parts {
		for width := 2; width <= 64; width *= 2 {
			for i := 0; i < 64; i += width {
				for j := range width / 2 {
					a, b := i+j, i+j+width/2
					v := s.roots[j*320/width] * parts[k][b]
					parts[k][a], parts[k][b] = parts[k][a]+v, parts[k][a]-v
				}
			}
		}
	}
	var bands [10]float64
	for i, weights := range s.bank {
		var z complex128
		for k := range parts {
			z += parts[k][i%64] * s.roots[i*k%320]
		}
		power := real(z)*real(z) + imag(z)*imag(z)
		for k, w := range weights {
			bands[k] += power * w
		}
	}
	for k, v := range bands {
		bands[k] = math.Log1p(v)
	}
	return bands
}

func (s *spectrum) features(ctx context.Context, p []byte) ([]feature, error) {
	var result []feature
	for len(p) > 0 {
		if err := ctx.Err(); err != nil {
			return nil, err
		}
		n := min(len(p), hop*2)
		result = append(result, feature{level: level(p[:n]), bands: s.bands(p), known: true})
		p = p[n:]
	}
	return result, nil
}

func envelopeCovered(ctx context.Context, units []session.Audio, jobs []row, fetch fetchPCM) (bool, error) {
	s := newSpectrum()
	cache := map[string][]feature{}
	for _, u := range units {
		pcm := u.Bytes[44:]
		var windows []int
		for i := 0; i < len(pcm); i += 20 * hop {
			if level(pcm[i:min(i+20*hop, len(pcm))]) >= -45 {
				windows = append(windows, i/(2*hop))
			}
		}
		if len(windows) == 0 {
			continue
		}
		upload, err := s.features(ctx, pcm)
		if err != nil {
			return false, err
		}
		track := make([]feature, ((len(upload)+9)/10)*10+2*pad)
		start := u.CaptureStart - 0.3
		if err = s.populate(ctx, track, start, jobs, cache, fetch); err != nil {
			return false, err
		}
		if !matchUnit(ctx, upload, track, windows) {
			return false, ctx.Err()
		}
	}
	return len(units) > 0, nil
}

func overlay(track, src []feature, start int) {
	for i := max(0, start); i < min(len(track), start+len(src)); i++ {
		if !track[i].known {
			track[i] = src[i-start]
		} else {
			track[i].level = max(track[i].level, src[i-start].level)
		}
	}
}

func matchUnit(ctx context.Context, upload, track []feature, windows []int) bool {
	if len(upload) < 25 {
		return false
	}
	blocks, length := speechBlocks(upload)
	if len(blocks) == 0 {
		return false
	}
	for shift := 0; shift <= 2*pad; shift++ {
		if ctx.Err() != nil {
			return false
		}
		record := track[shift : shift+len(upload)]
		if !heard(upload, record, windows) {
			continue
		}
		ok := true
		for _, i := range blocks {
			if !correlated(upload[i:i+length], record[i:i+length]) {
				ok = false
				break
			}
		}
		if ok {
			return true
		}
	}
	return false
}

func heard(upload, record []feature, windows []int) bool {
	for _, start := range windows {
		need, got := 0, 0
		for i := start; i < min(start+10, len(upload)); i++ {
			if upload[i].level >= -45 {
				need++
				if record[i].known && record[i].level >= min(-45, upload[i].level-15) {
					got++
				}
			}
		}
		if got*5 < need*4 {
			return false
		}
	}
	return true
}

func correlated(a, b []feature) bool {
	var left, right [10]float64
	n := 0.0
	for i, v := range b {
		if !v.known {
			continue
		}
		n++
		for k, x := range v.bands {
			left[k] += a[i].bands[k]
			right[k] += x
		}
	}
	if n < 3 {
		return false
	}
	var dot, x2, y2 float64
	for i, v := range b {
		if !v.known {
			continue
		}
		for k, z := range v.bands {
			x, y := a[i].bands[k]-left[k]/n, z-right[k]/n
			dot += x * y
			x2 += x * x
			y2 += y * y
		}
	}
	scale := math.Sqrt(x2 * y2)
	return scale > 0 && dot/scale >= 0.5
}

func (s *spectrum) populate(ctx context.Context, track []feature, start float64, jobs []row, cache map[string][]feature, fetch fetchPCM) error {
	var err error
	for _, j := range jobs {
		at := number(j["capture_at"])
		if at >= start+float64(len(track))/100 || at+number(j["duration_seconds"]) <= start {
			continue
		}
		id := field[string](j, "segment_id")
		if _, ok := cache[id]; !ok {
			data, e := fetch(ctx, j)
			if e != nil {
				return e
			}
			cache[id], err = s.features(ctx, data)
			if err != nil {
				return err
			}
		}
		overlay(track, cache[id], int(math.RoundToEven((at-start)*100)))
	}
	return nil
}

func speechBlocks(upload []feature) ([]int, int) {
	var blocks []int
	length := min(50, len(upload))
	for i := 0; ; i = min(i+10, len(upload)-length) {
		loud := 0
		for _, v := range upload[i : i+length] {
			if v.level >= -45 {
				loud++
			}
		}
		if loud >= 3 {
			blocks = append(blocks, i)
		}
		if i+length == len(upload) {
			break
		}
	}
	return blocks, length
}
