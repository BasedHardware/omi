"""Shared response bounds for Go batch admission and status RPCs."""

from enum import StrEnum

import httpx


class AdmissionFailure(StrEnum):
    PREFLIGHT = 'preflight'
    IDENTITY = 'identity'
    CONNECT = 'connect'
    TIMEOUT = 'timeout'
    TRANSPORT = 'transport'
    UNAUTHORIZED = 'unauthorized'
    FORBIDDEN = 'forbidden'
    INVALID = 'invalid'
    RECEIPT_CONFLICT = 'receipt_conflict'
    INVALID_ADMIT_SCOPE = 'invalid_admit_scope'
    INVALID_INGEST_MANIFEST = 'invalid_ingest_manifest'
    INVALID_RECORD_MANIFEST_KEY = 'invalid_record_manifest_key'
    INVALID_PREPARE_ENVELOPE = 'invalid_prepare_envelope'
    INVALID_PREPARE_AUDIO = 'invalid_prepare_audio'
    INVALID_PREPARE_MANIFEST_KEY = 'invalid_prepare_manifest_key'
    INVALID_STAGE_OBJECTS = 'invalid_stage_objects'
    INVALID_STORE_ENVELOPE = 'invalid_store_envelope'
    INVALID_STORE_CHUNK = 'invalid_store_chunk'
    INVALID_RECORD_UNBOUND = 'invalid_record_unbound'
    INVALID_RECORD_DECODE = 'invalid_record_decode'
    INVALID_RANGE_MERGE = 'invalid_range_merge'
    INVALID_FINISH_CONFLICT = 'invalid_finish_conflict'
    INVALID_CHUNK_KIND = 'invalid_chunk_kind'
    INVALID_CHUNK_STATE = 'invalid_chunk_state'
    INVALID_BIND_METADATA = 'invalid_bind_metadata'
    INVALID_BIND_TARGET = 'invalid_bind_target'
    INVALID_BIND_KIND = 'invalid_bind_kind'
    INVALID_STORE_MANIFEST = 'invalid_store_manifest'
    INVALID_RECORD_EXTERNAL = 'invalid_record_external'
    INVALID_RECORD_RANGES = 'invalid_record_ranges'
    INVALID_RECORD_FINISH = 'invalid_record_finish'
    INVALID_RECORD_COVERAGE = 'invalid_record_coverage'
    INVALID_CHUNK_SILENT = 'invalid_chunk_silent'
    INVALID_CHUNK_OBJECT = 'invalid_chunk_object'
    INVALID_CHUNK_UNKNOWN_STATE = 'invalid_chunk_unknown_state'
    INVALID_RECEIPT_MANIFEST = 'invalid_receipt_manifest'
    INVALID_STAGED_KEY = 'invalid_staged_key'
    INVALID_STAGED_METADATA = 'invalid_staged_metadata'
    INVALID_COVERED_CHANGED = 'invalid_covered_changed'
    INVALID_WAV_HEADER = 'invalid_wav_header'
    INVALID_WAV_SIZE = 'invalid_wav_size'
    INVALID_WAV_DUPLICATE_FORMAT = 'invalid_wav_duplicate_format'
    INVALID_WAV_DUPLICATE_DATA = 'invalid_wav_duplicate_data'
    INVALID_WAV_FORMAT = 'invalid_wav_format'
    INVALID_WIRE = 'invalid_wire'
    INVALID_ENVELOPE = 'invalid_envelope'
    INVALID_MANIFEST_EVIDENCE = 'invalid_manifest_evidence'
    INVALID_MANIFEST_CONTENT = 'invalid_manifest_content'
    INVALID_MANIFEST_KEY = 'invalid_manifest_key'
    INVALID_RECORD_KIND = 'invalid_record_kind'
    INVALID_RECORD_EXTERNAL_EVIDENCE = 'invalid_record_external_evidence'
    INVALID_RECORD_INVALID_RANGES = 'invalid_record_invalid_ranges'
    INVALID_RECORD_INVALID_FINISH = 'invalid_record_invalid_finish'
    INVALID_RECORD_TARGET = 'invalid_record_target'
    INVALID_EPOCH = 'invalid_epoch'
    INVALID_GENERATION = 'invalid_generation'
    INVALID_FUNDING = 'invalid_funding'
    INVALID_ROUTE = 'invalid_route'
    INVALID_CAPTURE = 'invalid_capture'
    INVALID_VENDOR_SPANS = 'invalid_vendor_spans'
    INVALID_METADATA = 'invalid_metadata'
    MISSING = 'missing'
    GONE = 'gone'
    HTTP = 'http'
    RECEIPT_BODY = 'receipt_body'
    RECEIPT_MISMATCH = 'receipt_mismatch'
    STAGED = 'staged'


class GoAdmissionUnavailable(RuntimeError):
    """No public success receipt can be issued."""

    def __init__(self, *args, reason: AdmissionFailure = AdmissionFailure.PREFLIGHT):
        super().__init__(*args)
        self.reason = reason


class AudioListUnavailable(GoAdmissionUnavailable):
    """Definitive: workerd has no valid leave-out list, so it recorded nothing of this call."""


class GoAdmissionRefused(GoAdmissionUnavailable):
    """Definitive: workerd refused the request (403/422) or it was never sent.

    Every other failure is ambiguous: workerd may still have admitted it.
    """


def read_workerd_receipt(response: httpx.Response, limit: int) -> bytearray:
    body = bytearray()
    for chunk in response.iter_bytes(chunk_size=limit + 1):
        if len(body) + len(chunk) > limit:
            raise ValueError('workerd receipt exceeds the response limit')
        body.extend(chunk)
    return body
