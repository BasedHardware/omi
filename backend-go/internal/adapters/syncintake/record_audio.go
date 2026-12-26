package syncintake

import (
	"bytes"
	"cmp"
	"context"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"io"
	"maps"
	"math"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"

	gcs "google.golang.org/api/storage/v1"

	api "github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/apix"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
	"github.com/BasedHardware/omi/backend-go/internal/platform/docstore"
	"github.com/BasedHardware/omi/backend-go/internal/session"
)

// RecordArtifacts reads immutable, owner-bound batch objects only.
type RecordArtifacts struct {
	Objects                            *gcs.ObjectsService
	Bucket, Private, Regional, Derived string
	Codec                              crypt.Codec
}

func (s *Store) compare(ctx context.Context, c apix.Call, b api.Batch, raw [][]byte, r *recordView, held string) api.RecordAnswer {
	envelope := held != ""
	packet := s.PacketEnforced(r.uid)
	key, memo := "", "off"
	if s.Waits.coverage {
		key = r.key(b, envelope, !envelope && packet)
		if key != "" {
			if s.Waits.get(ctx, coveragePrefix+key) == "1" {
				return s.Waits.pending(ctx, r, key, "hit", packet)
			}
			memo = "miss"
		}
	}
	proofCtx, cancel := context.WithTimeout(ctx, 30*time.Second)
	defer cancel()
	covered, err := s.prove(proofCtx, b, raw, r, envelope)
	if err != nil || proofCtx.Err() != nil {
		if envelope {
			return s.Waits.pending(ctx, r, "", "off", packet)
		}
		return wait("coverage_check_failed")
	}
	if !covered {
		// Packet enforcement has an independent proof. A PCM miss alone is
		// never authoritative for that memo or its signed ticket.
		if packet && !envelope {
			key, memo = "", "off"
		}
		s.Waits.remember(ctx, key)
		return s.Waits.pending(ctx, r, key, memo, packet)
	}
	return s.commitProof(ctx, c, b, raw, r, held, packet)
}

func (s *Store) commitProof(ctx context.Context, c apix.Call, b api.Batch, raw [][]byte, r *recordView, held string, packet bool) api.RecordAnswer {
	envelope := held != ""
	a := r.status()
	if !envelope && a.Status.JobID == "" {
		return a
	}
	err := s.Docs.Fenced(ctx, c, r.uid, func(tx *docstore.Tx) error {
		if e := r.recheck(tx, b); e != nil {
			return e
		}
		if envelope {
			entries, _ := inspect(b, raw)
			return s.settle(tx, r, held, entries)
		}
		alias := maps.Clone(r.canonical)
		alias["record_content_id"], alias["expires_at"] = r.content, s.Clock.Now().Add(45*24*time.Hour)
		ref, e := docstore.Doc("users", r.uid, "sync_content_ledger", b.ContentID)
		if e != nil {
			return e
		}
		return tx.Create(ref, alias)
	})
	if envelope {
		if err != nil {
			return s.Waits.pending(ctx, r, "", "off", packet)
		}
		return api.RecordAnswer{Covered: true}
	}
	if err != nil {
		return wait("alias_write_failed")
	}
	return a
}

type readBudget struct {
	objects int
	left    int64
}
type fetchPCM func(context.Context, row) ([]byte, error)

func (s *Store) prove(ctx context.Context, b api.Batch, raw [][]byte, r *recordView, envelope bool) (bool, error) {
	if len(r.jobs) == 0 {
		return false, nil
	}
	units, err := s.decode(ctx, b.Files, raw)
	if err != nil {
		return false, err
	}
	jobs := slices.Clone(r.jobs)
	for _, j := range jobs {
		start, duration := number(j["capture_at"]), number(j["duration_seconds"])
		if !(start > 0 && start < 253402300800 && duration > 0 && duration <= 7200) {
			return false, api.ErrUnavailable
		}
	}
	slices.SortFunc(jobs, func(a, b row) int {
		return cmp.Or(cmp.Compare(number(a["capture_at"]), number(b["capture_at"])), cmp.Compare(field[string](a, "segment_id"), field[string](b, "segment_id")))
	})
	budget := readBudget{8, 256 << 20}
	fetch := func(ctx context.Context, j row) ([]byte, error) { return s.audio(ctx, r, j, &budget) }
	if envelope {
		return envelopeCovered(ctx, units, jobs, fetch)
	}
	for _, unit := range units {
		ok, e := exact(ctx, unit, jobs, fetch)
		if !ok || e != nil {
			return false, e
		}
	}
	return len(units) > 0, nil
}

func exact(ctx context.Context, u session.Audio, jobs []row, fetch fetchPCM) (bool, error) {
	pcm := u.Bytes[44:]
	used := 0
	for _, j := range jobs {
		cursor := u.CaptureStart + float64(used)/32000
		start := number(j["capture_at"])
		if start+number(j["duration_seconds"]) <= cursor || start >= u.CaptureStart+u.Duration {
			continue
		}
		offset := int(math.RoundToEven((cursor-start)*sampleRate)) * 2
		if offset < 0 {
			return false, nil
		}
		src, err := fetch(ctx, j)
		if err != nil {
			return false, err
		}
		n := min(len(src)-offset, len(pcm)-used)
		if n <= 0 || !bytes.Equal(src[offset:offset+n], pcm[used:used+n]) {
			return false, nil
		}
		used += n
		if used == len(pcm) {
			return true, nil
		}
	}
	return false, nil
}

func (a RecordArtifacts) get(ctx context.Context, bucket, name, gen string, budget *readBudget) ([]byte, error) {
	generation, err := strconv.ParseInt(gen, 10, 64)
	if err != nil || generation <= 0 || strconv.FormatInt(generation, 10) != gen || bucket == "" || a.Objects == nil || budget.objects <= 0 || budget.left <= 0 {
		return nil, api.ErrUnavailable
	}
	budget.objects--
	res, err := a.Objects.Get(bucket, name).Generation(generation).IfGenerationMatch(generation).Context(ctx).Download()
	if err != nil {
		return nil, err
	}
	data, err := io.ReadAll(io.LimitReader(res.Body, budget.left+1))
	closeErr := res.Body.Close()
	budget.left -= int64(len(data))
	if err != nil || closeErr != nil || budget.left < 0 || len(data) == 0 {
		return nil, api.ErrUnavailable
	}
	return data, nil
}

func (s *Store) audio(ctx context.Context, r *recordView, j row, budget *readBudget) ([]byte, error) {
	a := s.Artifacts
	segment := field[string](j, "segment_id")
	prefix := "batch-pipeline/batch_pipeline_prod/owners/" + sha(r.uid) + "/audio/" + segment + "/"
	key, gen, ok := strings.Cut(field[string](j, "audio_uri"), "#")
	suffix, match := strings.CutPrefix(key, "gs://"+a.Bucket+"/"+prefix)
	if !ok || !match || !hexDigest(segment) || !regexp.MustCompile(`^[0-9a-f]{32}\.enc$`).MatchString(suffix) {
		return nil, api.ErrUnavailable
	}
	data, err := a.get(ctx, a.Bucket, prefix+suffix, gen, budget)
	if err != nil || !bytes.HasPrefix(data, []byte("OMIBP1")) {
		return nil, api.ErrUnavailable
	}
	kind := field[string](j, "unit_kind")
	if kind == "" {
		kind = "conversation"
	}
	aad, err := pythonJSON(row{"version": 1, "namespace": "batch_pipeline_prod", "owner_id": r.uid, "segment_id": segment, "capture_at": j["capture_at"],
		"duration_seconds": j["duration_seconds"], "unit_kind": kind, "conversation_id": r.cid, "kind": "audio", "protection": r.protection, "privacy_generation": r.generation, "audio_uri": ""}, false)
	if err != nil {
		return nil, err
	}
	body, err := a.Codec.OpenAAD(r.uid, base64.StdEncoding.EncodeToString(data[6:]), []byte(aad))
	if err != nil {
		return nil, err
	}
	if manifest, ok := bytes.CutPrefix(body, []byte("OMIRECORD1\n")); ok {
		return s.materialize(ctx, r, j, manifest, budget)
	}
	return pcm16(body)
}

func pcm16(data []byte) ([]byte, error) {
	if len(data) < 44 || string(data[:4]) != "RIFF" || string(data[8:16]) != "WAVEfmt " || binary.LittleEndian.Uint32(data[16:]) != 16 ||
		binary.LittleEndian.Uint32(data[20:]) != 0x10001 || binary.LittleEndian.Uint32(data[24:]) != 16000 || binary.LittleEndian.Uint16(data[34:]) != 16 {
		return nil, api.ErrUnavailable
	}
	for data = data[36:]; len(data) >= 8; {
		n := int(binary.LittleEndian.Uint32(data[4:]))
		if n > len(data)-8 || n%2 != 0 {
			break
		}
		if string(data[:4]) == "data" && n > 0 {
			return data[8 : 8+n], nil
		}
		data = data[8+n:]
	}
	return nil, api.ErrUnavailable
}

type reference struct {
	Bucket     string            `json:"bucket"`
	Path       string            `json:"path"`
	Generation any               `json:"generation"`
	SHA        string            `json:"pcm_sha256"`
	Start      *int              `json:"start_frame"`
	Offset     *int              `json:"offset_frame"`
	Frames     int               `json:"frames"`
	Rate       int               `json:"sample_rate"`
	Metadata   map[string]string `json:"metadata"`
}

func (s *Store) materialize(ctx context.Context, r *recordView, j row, data []byte, budget *readBudget) ([]byte, error) {
	var m struct {
		UID     string      `json:"owner_id"`
		CID     string      `json:"conversation_id"`
		At      float64     `json:"capture_at"`
		Context row         `json:"context"`
		Refs    []reference `json:"references"`
	}
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.UseNumber()
	if dec.Decode(&m) != nil || m.UID != r.uid || m.CID != r.cid || m.At != number(j["capture_at"]) || m.Context == nil || len(m.Refs) < 1 || len(m.Refs) > 4096 {
		return nil, api.ErrUnavailable
	}
	pcm := make([]byte, 2*int(math.RoundToEven(number(j["duration_seconds"])*sampleRate)))
	end := 0
	for _, ref := range m.Refs {
		if ref.Start == nil || ref.Offset == nil || *ref.Start < end || *ref.Offset < 0 || ref.Frames <= 0 || *ref.Start > len(pcm)/2-ref.Frames {
			return nil, api.ErrUnavailable
		}
		src, err := s.retained(ctx, r, ref, budget)
		if err != nil || *ref.Offset > len(src)/2-ref.Frames || sha(string(src)) != ref.SHA {
			return nil, api.ErrUnavailable
		}
		end = *ref.Start + ref.Frames
		copy(pcm[*ref.Start*2:end*2], src[*ref.Offset*2:])
	}
	return pcm, nil
}

func (s *Store) retained(ctx context.Context, r *recordView, ref reference, budget *readBudget) ([]byte, error) {
	a := s.Artifacts
	prefix := r.uid + "/" + r.cid + "/"
	live := strings.HasPrefix(ref.Path, "raw-live/"+prefix)
	if (!live && !strings.HasPrefix(ref.Path, "chunks/"+prefix)) || strings.Contains(ref.Path, "/../") || strings.Contains(ref.Path, "/./") ||
		ref.Bucket != a.Private && ref.Bucket != a.Derived && (!live || ref.Bucket != a.Regional) {
		return nil, api.ErrUnavailable
	}
	raw, err := a.get(ctx, ref.Bucket, ref.Path, fmt.Sprint(ref.Generation), budget)
	if err != nil {
		return nil, err
	}
	if strings.HasSuffix(ref.Path, ".enc") || ref.Metadata["encrypted"] == "true" {
		raw, err = a.decryptChunks(r.uid, raw)
		if err != nil {
			return nil, err
		}
	}
	return s.decodeRetained(ctx, ref, raw, live)
}
func (s *Store) decodeRetained(ctx context.Context, ref reference, raw []byte, live bool) ([]byte, error) {
	if live && sha(string(raw)) != ref.Metadata["sha256"] {
		return nil, api.ErrUnavailable
	}
	if live && ref.Metadata["format"] == "omi-wal-uint32le-opus-v1" && ref.Metadata["sample_rate"] == "16000" && ref.Metadata["channels"] == "1" {
		return s.samples(ctx, "record_fs1920", raw, maxPCM)
	}
	if strings.Contains(ref.Path, ".opus") || live && ref.Metadata["format"] != "pcm16le" || len(raw)%2 != 0 {
		return nil, api.ErrUnavailable
	}
	if ref.Rate != 0 && ref.Rate != sampleRate {
		if ref.Rate < 8000 || ref.Rate > 48000 || len(raw) == 0 {
			return nil, api.ErrUnavailable
		}
		return resample(raw, ref.Rate), nil
	}
	return raw, nil
}

func (a RecordArtifacts) decryptChunks(uid string, raw []byte) ([]byte, error) {
	var decoded []byte
	for len(raw) > 0 {
		block, n, e := a.Codec.OpenAudioChunk(uid, raw)
		if e != nil || n <= 0 {
			return nil, api.ErrUnavailable
		}
		decoded = append(decoded, block...)
		raw = raw[n:]
	}
	return decoded, nil
}
