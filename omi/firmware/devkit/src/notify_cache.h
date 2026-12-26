#ifndef NOTIFY_CACHE_H
#define NOTIFY_CACHE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <zephyr/kernel.h>

/*
 * Notification audio cache (Option A: SD card).
 *
 * Stores pre-rendered notification clips on SD card for offline playback.
 * Current playback path is BLE-streamed; this module adds:
 *  - store: write clip with metadata
 *  - index/expire: manifest + TTL/max-size enforcement
 *  - playback scheduler: background worker feeds clip to speaker
 */

#define NOTIFY_CACHE_DIR "/SD:/notify"
#define NOTIFY_CACHE_MANIFEST "/SD:/notify/manifest.bin"
#define NOTIFY_CACHE_MAGIC 0x4F4D4943U /* "OMIC" */
#define NOTIFY_CACHE_VERSION 1
#define NOTIFY_CACHE_MAX_CLIPS 32
#define NOTIFY_CACHE_MAX_BYTES (2U * 1024U * 1024U)
/*
 * The speaker path stages a clip into a 10000-byte slab and expands every mono
 * 16-bit sample into two channel words (2 bytes written per source byte), so
 * the largest clip it can carry is 5000 bytes (~2.5 s of 8 kHz PCM16 mono).
 * Raise this together with speaker.c's staging buffer, not before.
 */
#define NOTIFY_CACHE_MAX_CLIP_BYTES 5000U
#define NOTIFY_CACHE_ID_LEN 32

enum notify_cache_format {
    NOTIFY_CACHE_FMT_PCM16_MONO_8K = 1,
    NOTIFY_CACHE_FMT_ULAW_MONO_8K = 2,
};

struct notify_cache_clip_meta {
    uint32_t magic;
    uint16_t version;
    uint16_t format;
    uint32_t sample_rate;
    uint16_t channels;
    uint16_t reserved;
    uint32_t payload_len;
    uint32_t crc32;
    uint32_t created_at;
    uint32_t expires_at;
    char id[NOTIFY_CACHE_ID_LEN];
} __packed;

int notify_cache_init(void);
int notify_cache_store(const char *id,
                       uint32_t created_at,
                       uint32_t expires_at,
                       uint16_t format,
                       const uint8_t *data,
                       uint32_t len);
int notify_cache_enqueue_file(const char *path); /* for prewritten clips */
int notify_cache_play_next(void);
int notify_cache_delete(const char *id);
int notify_cache_expire_sweep(uint32_t now_epoch_s);
size_t notify_cache_count(void);
bool notify_cache_is_playing(void);
void notify_cache_stop(void);
/* Called by the BLE transport for every accepted speaker packet so playback
 * can defer while a live stream is in progress. */
void notify_cache_note_ble_audio(void);
int notify_cache_audio_lock(k_timeout_t timeout);
void notify_cache_audio_unlock(void);
void notify_cache_set_epoch(uint32_t epoch_s);
uint32_t notify_cache_get_epoch(void);

#endif
