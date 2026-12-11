package rules

import (
	"math"
	"strings"
	"time"
)

// PreviewManifest is the immutable metadata of one signed preview build, identified by its
// branch slug and the full commit that produced it.
type PreviewManifest struct {
	Slug         string
	SourceSHA    string
	DMGURL       string
	DMGSHA256    string
	AppName      string
	BundleID     string
	URLScheme    string
	BuiltAt      string
	Signer       string
	Notarization string
	Notes        Text
	BackendURL   Text
}

// Fields returns the manifest as the stored document, with Python's field names.
func (m PreviewManifest) Fields() map[string]any {
	fields := map[string]any{
		"slug": m.Slug, "source_sha": m.SourceSHA, "dmg_url": m.DMGURL, "dmg_sha256": m.DMGSHA256,
		"app_name": m.AppName, "bundle_id": m.BundleID, "url_scheme": m.URLScheme, "built_at": m.BuiltAt,
		"signer": m.Signer, "notarization": m.Notarization, "notes": nil, "backend_url": nil,
	}
	if m.Notes.Set {
		fields["notes"] = m.Notes.Value
	}
	if m.BackendURL.Set {
		fields["backend_url"] = m.BackendURL.Value
	}
	return fields
}

const (
	previewBucketHost = "storage.googleapis.com"
	previewBucket     = "omi_macos_updates"
	maxPreviewNotes   = 2000
)

// PreviewSlug validates a branch-derived slug: 1 to 63 lowercase letters, digits and inner
// hyphens. It is path-safe by construction.
func PreviewSlug(raw any) (string, *RefusalError) {
	text, ok := raw.(string)
	if !ok {
		return "", refuse(RefusalParameter, "slug_not_text")
	}
	slug := trimPy(text)
	if len(slug) == 0 || len(slug) > 63 || slug[0] == '-' || slug[len(slug)-1] == '-' {
		return "", refuse(RefusalState, "slug_form")
	}
	for i := range len(slug) {
		c := slug[i]
		if (c < 'a' || c > 'z') && (c < '0' || c > '9') && c != '-' {
			return "", refuse(RefusalState, "slug_form")
		}
	}
	return slug, nil
}

// PreviewSourceSHA validates a full commit id and lowercases it.
func PreviewSourceSHA(raw any) (string, *RefusalError) {
	text, ok := raw.(string)
	if !ok {
		return "", refuse(RefusalParameter, "source_sha_not_text")
	}
	sha := strings.ToLower(trimPy(text))
	if !hexLower(sha, 40) || len(trimPy(text)) != 40 {
		return "", refuse(RefusalParameter, "source_sha_form")
	}
	return sha, nil
}

func previewRequired(data map[string]any, key string, limit int) (string, *RefusalError) {
	text, ok := data[key].(string)
	if !ok || trimPy(text) == "" {
		return "", refuse(RefusalParameter, key+"_required")
	}
	text = trimPy(text)
	if runeLen(text) > limit {
		return "", refuse(RefusalState, key+"_too_long")
	}
	return text, nil
}

func previewOptional(data map[string]any, key string, limit int) (Text, *RefusalError) {
	if data[key] == nil {
		return Text{}, nil
	}
	text, ok := data[key].(string)
	if !ok {
		return Text{}, refuse(RefusalParameter, key+"_not_text")
	}
	text = trimPy(text)
	if runeLen(text) > limit {
		return Text{}, refuse(RefusalState, key+"_too_long")
	}
	return Text{Value: text, Set: text != ""}, nil
}

func runeLen(s string) int { return len([]rune(s)) }

func httpsURL(value, key string) (splitURL, *RefusalError) {
	u, ok := parseURL(value)
	if !ok || u.scheme != "https" || u.authority == "" {
		return splitURL{}, refuse(RefusalParameter, key+"_not_https")
	}
	return u, nil
}

// PreviewIdentity is the app identity a slug's builds share, so each preview branch
// installs side by side. digest is the SHA-256 of the slug.
func PreviewIdentity(digest [32]byte) string {
	const hex = "0123456789abcdef"
	id := []byte{'p'}
	for _, b := range digest[:5] {
		id = append(id, hex[b>>4], hex[b&0xf])
	}
	return string(id)
}

// NormalizePreview validates and narrows a preview's metadata. identity is
// PreviewIdentity of the slug's digest; the bundle id and URL scheme must be derived from it,
// and the artifact URL must be the canonical immutable object for this slug and commit.
func NormalizePreview(data map[string]any, identityOf func(slug string) string) (PreviewManifest, *RefusalError) {
	var m PreviewManifest
	var err *RefusalError
	steps := []func() *RefusalError{
		func() *RefusalError { return previewSubject(data, &m) },
		func() *RefusalError { return previewAppIdentity(data, &m, identityOf) },
		func() *RefusalError { return previewArtifact(data, &m) },
	}
	for _, step := range steps {
		if err = step(); err != nil {
			return PreviewManifest{}, err
		}
	}
	return m, nil
}

func previewSubject(data map[string]any, m *PreviewManifest) *RefusalError {
	slug, err := previewRequired(data, "slug", 63)
	if err != nil {
		return err
	}
	if m.Slug, err = PreviewSlug(slug); err != nil {
		return err
	}
	sha, err := previewRequired(data, "source_sha", 40)
	if err != nil {
		return err
	}
	m.SourceSHA, err = PreviewSourceSHA(sha)
	return err
}

func previewAppIdentity(data map[string]any, m *PreviewManifest, identityOf func(string) string) *RefusalError {
	var err *RefusalError
	if m.AppName, err = previewRequired(data, "app_name", 128); err != nil {
		return err
	}
	if !strings.HasPrefix(m.AppName, "Omi Preview") {
		return refuse(RefusalState, "app_name_not_preview")
	}
	identity := identityOf(m.Slug)
	if m.BundleID, err = previewRequired(data, "bundle_id", 96); err != nil {
		return err
	}
	if m.BundleID != "com.omi.preview."+identity {
		return refuse(RefusalState, "bundle_id_not_derived")
	}
	if m.URLScheme, err = previewRequired(data, "url_scheme", 96); err != nil {
		return err
	}
	if m.URLScheme != "omi-preview-"+identity {
		return refuse(RefusalState, "url_scheme_not_derived")
	}
	notarization, err := previewRequired(data, "notarization", 32)
	if err != nil {
		return err
	}
	if m.Notarization = strings.ToLower(notarization); m.Notarization != "stapled" {
		return refuse(RefusalState, "not_stapled")
	}
	return nil
}

func previewArtifact(data map[string]any, m *PreviewManifest) *RefusalError {
	url, err := previewRequired(data, "dmg_url", 2048)
	if err != nil {
		return err
	}
	u, err := httpsURL(url, "dmg_url")
	if err != nil {
		return err
	}
	want := "/" + previewBucket + "/previews/" + m.Slug + "/" + m.SourceSHA + "/Omi-Preview.dmg"
	if u.authority != previewBucketHost || u.path != want || u.params != "" || u.query != "" || u.fragment != "" {
		return refuse(RefusalState, "dmg_url_not_canonical")
	}
	m.DMGURL = url
	digest, err := previewRequired(data, "dmg_sha256", 64)
	if err != nil {
		return err
	}
	if m.DMGSHA256 = strings.ToLower(digest); !hexLower(m.DMGSHA256, 64) {
		return refuse(RefusalParameter, "dmg_sha256_form")
	}
	if m.BuiltAt, err = previewRequired(data, "built_at", 64); err != nil {
		return err
	}
	if !previewTimestamp(m.BuiltAt) {
		return refuse(RefusalParameter, "built_at_form")
	}
	if m.Signer, err = previewRequired(data, "signer", 512); err != nil {
		return err
	}
	if m.Notes, err = previewOptional(data, "notes", maxPreviewNotes); err != nil {
		return err
	}
	if m.BackendURL, err = previewOptional(data, "backend_url", 2048); err != nil {
		return err
	}
	if m.BackendURL.Set {
		_, err = httpsURL(m.BackendURL.Value, "backend_url")
	}
	return err
}

// previewTimestamp accepts an ISO 8601 date and time with an optional "Z" or numeric offset.
func previewTimestamp(value string) bool {
	value = strings.TrimSuffix(value, "Z")
	if cut := strings.LastIndexAny(value, "+-"); cut > 10 {
		offset := value[cut+1:]
		if len(offset) != 5 || offset[2] != ':' || !twoDigitsBelow(offset[:2], 24) || !twoDigitsBelow(offset[3:], 60) {
			return false
		}
		value = value[:cut]
	}
	return isoDateTime(value) || isoDate(value)
}

// PreviewPointer is a slug's mutable pointer to its current preview build.
type PreviewPointer struct {
	Slug       string
	SourceSHA  string
	Generation int64
	UpdatedAt  time.Time
}

// StoredPreviewPointer is the pointer document as read, before it is trusted.
type StoredPreviewPointer struct {
	Exists     bool
	Slug       any
	SourceSHA  any
	Generation any
}

// AdvancePreview moves a slug's pointer to a manifest. changed is false when the pointer
// already names the commit. expected, when sent, must equal the current generation.
func AdvancePreview(current StoredPreviewPointer, m PreviewManifest, expected *int64, now time.Time) (PreviewPointer, bool, *RefusalError) {
	generation, ok := Generation(current.Generation)
	if !ok {
		return PreviewPointer{}, false, refuse(RefusalParameter, "generation_form")
	}
	if expected != nil && *expected != generation {
		return PreviewPointer{}, false, refuse(RefusalGeneration, "generation_mismatch")
	}
	if current.Exists && textOf(current.SourceSHA) == m.SourceSHA {
		return PreviewPointer{}, false, nil
	}
	if generation == math.MaxInt64 {
		return PreviewPointer{}, false, refuse(RefusalGeneration, "generation_exhausted")
	}
	return PreviewPointer{Slug: m.Slug, SourceSHA: m.SourceSHA, Generation: generation + 1, UpdatedAt: now}, true, nil
}

// DelistPreview validates a compare-and-delete of a slug's pointer and returns the
// generation that was removed. The immutable manifests are kept.
func DelistPreview(current StoredPreviewPointer, slug string, expected int64) (int64, *RefusalError) {
	sha, isText := current.SourceSHA.(string)
	if textOf(current.Slug) != slug || !isText {
		return 0, refuse(RefusalState, "pointer_malformed")
	}
	if _, err := PreviewSourceSHA(sha); err != nil {
		return 0, err
	}
	generation, ok := Generation(current.Generation)
	if !ok {
		return 0, refuse(RefusalParameter, "generation_form")
	}
	if expected != generation {
		return 0, refuse(RefusalGeneration, "generation_mismatch")
	}
	return generation, nil
}
