"""The complete automatic-report wire allowlist. No arbitrary property bags or diagnostic strings."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Count = Annotated[int, Field(ge=0, le=2147483647)]
Timestamp = Annotated[int, Field(ge=1, lt=4102444800000)]
Digest = Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
Receipt = Annotated[
    str, Field(pattern=r'^(bp_(wh_)?[0-9a-f]{64}|(bp_)?[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$')
]


class StrictReport(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Chunk(StrictReport):
    key: Digest
    start_ms: Timestamp
    end_ms: Timestamp
    estimated: bool
    state: Literal[
        'empty_local',
        'miss',
        'uploaded',
        'synced',
        'corrupted',
        'outsideRecoveryWindow',
        'unsupportedAudio',
        'uploadRejected',
    ]
    sealed_ms: Timestamp | None = None
    phone_accepted_ms: Timestamp | None = None
    phone_confirmed_ms: Timestamp | None = None
    receipt: Receipt | None = None

    @model_validator(mode='after')
    def ordered(self):
        if self.end_ms < self.start_ms:
            raise ValueError('invalid interval')
        return self


class Health(StrictReport):
    reconnects: Count | None = None
    failed_connects: Count | None = None
    battery_min: Annotated[int, Field(ge=0, le=100)] | None = None
    battery_max: Annotated[int, Field(ge=0, le=100)] | None = None
    packets_received: Count | None = None
    packets_expected: Count | None = None
    pending_audio_ms: Annotated[int, Field(ge=0, lt=2**53)] | None = None
    weakest_disconnect_rssi: Annotated[int, Field(ge=-127, le=-1)] | None = None


Bytes = Annotated[int, Field(ge=0, le=2**53 - 1)]


class PhoneInterval(StrictReport):
    interval_id: Digest
    start_ms: Timestamp
    end_ms: Timestamp
    mode: Literal['phone_live', 'phone_batch', 'pendant_live', 'pendant_batch', 'upload']
    network: Literal['wifi', 'cellular', 'offline', 'other', 'mixed', 'unknown']
    app_state: Literal['resumed', 'inactive', 'hidden', 'paused', 'detached', 'mixed', 'unknown']
    cpu_ms: Bytes | None = None
    rss_start_bytes: Bytes
    rss_end_bytes: Bytes
    unplugged_endpoint_drop_pp: Annotated[int, Field(ge=0, le=100)] | None = None
    thermal_elevated: bool | None = None
    wal_written_bytes: Bytes
    batch_body_attempted_bytes: Bytes
    ble_bytes: Bytes
    websocket_bytes: Bytes

    @model_validator(mode='after')
    def positive_window(self):
        if not 0 < self.end_ms - self.start_ms <= 1200000:
            raise ValueError('invalid resource interval')
        return self


class CaptureInterval(StrictReport):
    start_ms: Timestamp
    end_ms: Timestamp
    ble_frames: Count | None = None
    persisted_frames: Count
    upload_attempts: Count
    receipts: Count
    pending_ranges: Count | None = None
    pending_wals: Count | None = None


class PhoneStorage(StrictReport):
    observed_ms: Timestamp
    audio_bytes: Bytes
    database_bytes: Bytes
    model_bytes: Bytes
    cache_bytes: Bytes
    other_bytes: Bytes


class ChunkReport(StrictReport):
    version: Literal[1]
    window: Count
    observed_ms: Timestamp
    since_ms: Timestamp
    platform: Literal['ios', 'android']
    build: Count | None = None
    firmware: Annotated[str, Field(pattern=r'^\d{1,4}\.\d{1,4}\.\d{1,4}$')] | None = None
    report_id: Digest
    page: Annotated[int, Field(ge=0, lt=64)]
    pages: Annotated[int, Field(ge=1, le=64)]
    omitted: Count
    health: Health
    phone_intervals: list[PhoneInterval] | None = Field(default=None, max_length=128)
    capture_intervals: list[CaptureInterval] | None = Field(default=None, max_length=192)
    phone_storage: PhoneStorage | None = None
    chunks: list[Chunk] = Field(max_length=200)

    @model_validator(mode='after')
    def valid_page(self):
        if self.page >= self.pages or self.window != self.observed_ms // 43_200_000 or self.since_ms > self.observed_ms:
            raise ValueError('invalid report window')
        if self.page and (self.phone_intervals is not None or self.phone_storage is not None):
            raise ValueError('phone resources belong on the first page')
        if self.page and self.capture_intervals is not None:
            raise ValueError('capture counts belong on the first page')
        previous = self.since_ms
        for counts in self.capture_intervals or ():
            if (
                not (previous <= counts.start_ms < counts.end_ms <= self.observed_ms)
                or counts.end_ms - counts.start_ms > 600000
            ):
                raise ValueError('invalid capture interval')
            previous = counts.end_ms
        previous = self.since_ms
        for interval in self.phone_intervals or ():
            if interval.start_ms < previous or interval.end_ms > self.observed_ms:
                raise ValueError('overlapping or out-of-window resources')
            previous = interval.end_ms
        floor = self.observed_ms - 30 * 86_400_000
        if self.phone_storage and not floor <= self.phone_storage.observed_ms <= self.observed_ms:
            raise ValueError('storage outside report retention window')
        if self.since_ms < floor or any(
            stamp is not None and not floor <= stamp <= self.observed_ms
            for chunk in self.chunks
            for stamp in (
                chunk.start_ms,
                chunk.end_ms,
                chunk.sealed_ms,
                chunk.phone_accepted_ms,
                chunk.phone_confirmed_ms,
            )
        ):
            raise ValueError('timestamp outside report retention window')
        return self


class SupportLookup(StrictReport):
    uid: Annotated[str, Field(min_length=1, max_length=128, pattern=r'^[A-Za-z0-9_-]+$')]
    window: Count
    after: Digest | None = None
