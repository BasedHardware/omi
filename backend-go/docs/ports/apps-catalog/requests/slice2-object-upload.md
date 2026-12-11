# Request: a public object upload port

To: `gp-00-captain`. From: `gp-17-appscatalog` (Slice 2a route 9; 2b logos).

**What.**

```go
type PublicObjects interface {
    // Put writes body to bucket/path with contentType and cacheControl and returns its public URL.
    // Callers pass a fixed contentType; route 9 always passes "image/jpeg".
    Put(ctx context.Context, bucket, path, contentType, cacheControl string, body []byte) (url string, err error)
    // Delete removes bucket/path; used by 2b logo replacement only, and only for a URL under bucket.
    Delete(ctx context.Context, bucket, path string) error
}
```

**Why.** `POST /v1/app/thumbnails` uploads to `BUCKET_APP_THUMBNAILS/{ulid}.jpg` with `public, no-cache` (`backend/utils/other/storage.py:2463-2469`). Go's route 9 calls `Put` with the fixed `Content-Type: image/jpeg`; the content type is never taken from the client's multipart header. The 2b logo writes go to `BUCKET_PLUGINS_LOGOS/{app_id}.png` (`:2440-2460`). `internal/platform/objectlake` is a reader of encrypted segments and has no public write.

**Until it lands.** Route 9 does not mount.
