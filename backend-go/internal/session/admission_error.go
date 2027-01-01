package session

import "errors"

// Only this package constructs admissionError. Callers retain errors.Is(err, ErrInvalid)
// and can extract a fixed site without exposing an error message or upload data.
type admissionError string

func (admissionError) Error() string { return ErrInvalid.Error() }
func (admissionError) Unwrap() error { return ErrInvalid }

// AdmissionDetail returns the closed rejection site, including through wrapped errors.
func AdmissionDetail(err error) string {
	if site, ok := errors.AsType[admissionError](err); ok {
		return string(site)
	}
	return "unknown"
}

// Session admission validation sites. Keep the Python edge allowlist in sync.
const (
	ErrAdmitScope         admissionError = "admit_scope"
	ErrIngestManifest     admissionError = "ingest_manifest"
	ErrRecordManifestKey  admissionError = "record_manifest_key"
	ErrPrepareEnvelope    admissionError = "prepare_envelope"
	ErrPrepareAudio       admissionError = "prepare_audio"
	ErrPrepareManifestKey admissionError = "prepare_manifest_key"
	ErrStageObjects       admissionError = "stage_objects"

	ErrStoreEnvelope     admissionError = "store_envelope"
	ErrStoreChunk        admissionError = "store_chunk"
	ErrRecordUnbound     admissionError = "record_unbound"
	ErrRecordDecode      admissionError = "record_decode"
	ErrRangeMerge        admissionError = "range_merge"
	ErrFinishConflict    admissionError = "finish_conflict"
	ErrChunkKind         admissionError = "chunk_kind"
	ErrChunkState        admissionError = "chunk_state"
	ErrBindMetadata      admissionError = "bind_metadata"
	ErrBindTarget        admissionError = "bind_target"
	ErrBindKind          admissionError = "bind_kind"
	ErrStoreManifest     admissionError = "store_manifest"
	ErrRecordExternal    admissionError = "record_external"
	ErrRecordRanges      admissionError = "record_ranges"
	ErrRecordFinish      admissionError = "record_finish"
	ErrRecordCoverage    admissionError = "record_coverage"
	ErrChunkSilent       admissionError = "chunk_silent"
	ErrChunkObject       admissionError = "chunk_object"
	ErrChunkUnknownState admissionError = "chunk_unknown_state"
	ErrReceiptManifest   admissionError = "receipt_manifest"
	ErrStagedKey         admissionError = "staged_key"
	ErrStagedMetadata    admissionError = "staged_metadata"
	ErrCoveredChanged    admissionError = "covered_changed"

	ErrWAVHeader          admissionError = "wav_header"
	ErrWAVSize            admissionError = "wav_size"
	ErrWAVDuplicateFormat admissionError = "wav_duplicate_format"
	ErrWAVDuplicateData   admissionError = "wav_duplicate_data"
	ErrWAVFormat          admissionError = "wav_format"
)
