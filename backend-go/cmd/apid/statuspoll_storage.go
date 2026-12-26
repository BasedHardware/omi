package main

import (
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/binary"
	"fmt"
	"hash/crc32"
	"io"
	"maps"
	"os"
	"regexp"
	"strconv"
	"strings"
	"sync"

	gcs "google.golang.org/api/storage/v1"

	"github.com/BasedHardware/omi/backend-go/internal/adapters/opusdec"
	"github.com/BasedHardware/omi/backend-go/internal/api/synchttp"
	"github.com/BasedHardware/omi/backend-go/internal/platform/crypt"
)

func originalVerifier() func(context.Context, map[string]any) error {
	open := sync.OnceValues(syncObjectReader)
	private := os.Getenv("BUCKET_PRIVATE_CLOUD_SYNC")
	if private == "" {
		private = "omi-private-cloud-sync"
	}
	regional := strings.TrimSpace(os.Getenv("BUCKET_AUDIO_CANONICAL_REGIONAL"))
	if regional == strings.TrimSpace(os.Getenv("BUCKET_AUDIO_DERIVED")) {
		regional = ""
	}
	secret := os.Getenv("ENCRYPTION_SECRET")
	return func(ctx context.Context, row map[string]any) error {
		bucket := pollValue[string](row["archive_bucket"])
		if bucket == "" || bucket != private && bucket != regional || row["data_protection_level"] == "enhanced" && crypt.Check(secret) != nil {
			return synchttp.ErrUnavailable
		}
		objects, err := open()
		if err != nil {
			return err
		}
		return verifyArchive(ctx, objects, crypt.New(secret), row)
	}
}

var reservationPattern = regexp.MustCompile(`^[a-f0-9]{32}$`)

func verifyArchive(ctx context.Context, objects *gcs.ObjectsService, codec crypt.Codec, row map[string]any) error {
	entries := pollValue[[]any](row["files"])
	if len(entries) != 1 {
		return synchttp.ErrUnavailable
	}
	entry := pollValue[map[string]any](entries[0])
	uid := pollValue[string](row["owner_id"])
	cid := pollValue[string](row["conversation_id"])
	key := pollValue[string](row["file_id"])
	hash := pollValue[string](entry["sha256"])
	size := pollValue[int64](entry["size"])
	reservation := pollValue[string](row["reservation_id"])
	bucket := pollValue[string](row["archive_bucket"])
	if !reservationPattern.MatchString(reservation) || !pollDigest(hash) || entry["codec"] != "opus" || size <= 0 || size > 16<<20 || uid == "." || uid == ".." || cid == "." || cid == ".." || strings.ContainsAny(uid+cid, "/") {
		return synchttp.ErrUnavailable
	}
	path := fmt.Sprintf("record-wal/%s/%s/%s/%s/%s.bin", uid, cid, key, reservation, hash)
	encrypted := row["data_protection_level"] == "enhanced"
	if encrypted {
		path += ".enc"
	}
	meta, err := objects.Get(bucket, path).Context(ctx).Do()
	if err != nil {
		return err
	}
	generation := strconv.FormatInt(meta.Generation, 10)
	uri := "gs://" + bucket + "/" + path + "#" + generation
	receipt := pollValue[map[string]any](row["receipt"])
	if meta.Size > (16<<20)+65536 {
		return synchttp.ErrUnavailable
	}
	if meta.Bucket != bucket || meta.Name != path || meta.Generation <= 0 || meta.Size == 0 || meta.Size > uint64(size)+65536 || meta.Crc32c == "" || receipt["generation"] != generation || receipt["stored_size"] != int64(meta.Size) {
		return synchttp.ErrUnavailable
	}
	expected := map[string]string{"custody_schema": "audio_custody_v1", "conversation_id": cid, "format": "omi-wal-uint32le-opus-v1", "wal_file_id": key, "wal_size": strconv.FormatInt(size, 10), "sha256": hash, "codec": "opus", "sample_rate": "16000", "channels": "1", "encrypted": strconv.FormatBool(encrypted)}
	for k, v := range expected {
		if meta.Metadata[k] != v {
			return synchttp.ErrUnavailable
		}
	}
	if err = verifyPackets(ctx, objects, codec, uid, meta, entry, encrypted); err != nil {
		return err
	}
	live, err := objects.Get(bucket, path).Context(ctx).Do()
	if err != nil || live.Generation != meta.Generation || !maps.Equal(live.Metadata, meta.Metadata) {
		return synchttp.ErrUnavailable
	}
	if len(receipt) != 8 || receipt["uri"] != uri || row["uri"] != uri || receipt["size"] != size || receipt["sha256"] != hash || receipt["file_id"] != key || receipt["name"] != pollValue[string](entry["name"]) || receipt["crc32c"] != meta.Crc32c {
		return synchttp.ErrUnavailable
	}
	return nil
}

func verifyPackets(ctx context.Context, objects *gcs.ObjectsService, codec crypt.Codec, uid string, meta *gcs.Object, entry map[string]any, encrypted bool) error {
	res, err := objects.Get(meta.Bucket, meta.Name).Generation(meta.Generation).IfGenerationMatch(meta.Generation).Context(ctx).Download()
	if err != nil {
		return err
	}
	data, err := io.ReadAll(io.LimitReader(res.Body, (16<<20)+65537))
	closeErr := res.Body.Close()
	if err != nil || closeErr != nil || uint64(len(data)) != meta.Size {
		return synchttp.ErrUnavailable
	}
	checksum := binary.BigEndian.AppendUint32(nil, crc32.Checksum(data, crc32.MakeTable(crc32.Castagnoli)))
	if base64.StdEncoding.EncodeToString(checksum) != meta.Crc32c {
		return synchttp.ErrUnavailable
	}
	if encrypted {
		plain, n, e := codec.OpenAudioChunk(uid, data)
		if e != nil || n != len(data) {
			return synchttp.ErrUnavailable
		}
		data = plain
	}
	if int64(len(data)) != entry["size"] || fmt.Sprintf("%x", sha256.Sum256(data)) != entry["sha256"] {
		return synchttp.ErrUnavailable
	}
	return verifySampleCount(ctx, data, pollValue[int64](entry["sample_count"]))
}

func verifySampleCount(ctx context.Context, data []byte, want int64) error {
	_, err := readWAL(ctx, data, 16000, func(pcm []byte) error { want -= int64(len(pcm) / 2); return nil })
	if err != nil || want != 0 {
		return synchttp.ErrUnavailable
	}
	return nil
}

func readWAL(ctx context.Context, data []byte, rate int, consume func([]byte) error) (count int, err error) {
	dec, err := opusdec.NewOpus(rate)
	if err != nil {
		return 0, err
	}
	defer func() {
		if e := dec.Close(); err == nil {
			err = e
		}
	}()
	var buf []byte
	for len(data) > 0 {
		if len(data) < 4 || ctx.Err() != nil {
			return 0, synchttp.ErrUnavailable
		}
		n := int(binary.LittleEndian.Uint32(data))
		data = data[4:]
		if n < 1 || n > 65536 || n > len(data) {
			return 0, synchttp.ErrUnavailable
		}
		buf, err = dec.Decode(buf[:0], data[:n])
		if err != nil {
			return 0, err
		}
		if err = consume(buf); err != nil {
			return 0, err
		}
		count++
		data = data[n:]
	}
	return count, nil
}
