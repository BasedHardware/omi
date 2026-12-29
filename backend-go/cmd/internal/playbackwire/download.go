package playbackwire

import (
	"strings"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/playbackworker"
	"github.com/BasedHardware/omi/backend-go/internal/adapters/syncstore"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

// File connects both playback sources to the same tenant, bucket and codec configuration.
func File(p synchttp.AudioPorts, stage, secret string, env func(string) string) synchttp.FilePorts {
	a, ok := p.Artifacts.(syncstore.Artifacts)
	if !ok {
		return synchttp.FilePorts{AudioPorts: p}
	}
	regional := strings.TrimSpace(env("BUCKET_AUDIO_CANONICAL_REGIONAL"))
	if regional == a.Bucket || regional == a.Derived {
		regional = ""
	}
	buckets := []string{a.Bucket}
	if strings.EqualFold(env("AUDIO_DERIVED_CHUNKS_SKIP_ENABLED"), "false") && a.Derived != "" && a.Derived != a.Bucket {
		buckets = append(buckets, a.Derived)
	}
	codec := crypt.New(secret)
	read := !strings.EqualFold(env("AUDIO_ARCHIVE_READ_ENABLED"), "false")
	chunks := playbackworker.Chunks{Objects: a.Objects, Docs: a.Docs, Regional: regional, Codec: &codec, DisableGapped: strings.EqualFold(env("RAW_LIVE_GAPPED_PACKS_ENABLED"), "false"),
		Buckets: func(string) []string { return buckets }, RawEnabled: func(string) bool { return read },
		Opus: func(rate int) (playbackworker.Decoder, error) { return opusdec.NewOpus(rate) }}
	originals := syncstore.Originals{Artifacts: a, Stage: stage, Regional: regional, Codec: codec, Decode: chunks.Original}
	return synchttp.FilePorts{AudioPorts: p, PCM: chunks.Inline, Original: originals.Read}
}
