// Runs one boot of the real CV1 storage writer on the host. make_fixture.py
// puts the firmware's own functions, cut unchanged from a release tag, into
// firmware_functions.inc; this file only stands in for the platform around them.
//
// stdin:  'F' <u8 size> <frame>   encoder output, 20 ms after the one before
//         'T' <u32 LE seconds>    set the RTC (0: not valid)
//         'D'                     drain, as the new firmware does when recording stops
// stdout: the 444-byte records in the order the card would get them
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define MAX_WRITE_SIZE 440
#define RAW_AUDIO_TIMESTAMP_BYTES 4U
#define RAW_AUDIO_PACKET_BYTES (RAW_AUDIO_TIMESTAMP_BYTES + MAX_WRITE_SIZE)
#define RAW_BATCH_HEADER_BYTES 32U
#define RAW_PACKETS_PER_BATCH 36U
#define SD_REQ_QUEUE_MSGS 100
#define LOG_WRN(...) ((void) 0)
#define LOG_ERR(...) ((void) 0)
#define RING_BUFFER_HEADER_SIZE 2
#define OPUS_PREFIX_LENGTH 1

typedef struct {
    struct {
        struct {
            uint8_t buf[MAX_WRITE_SIZE];
            size_t len;
            uint32_t live_session;
            uint16_t live_index;
        } write;
    } u;
} sd_req_t;

static uint8_t tx_buffer[2 + 255];
static uint32_t tx_buffer_size;
static uint16_t buffer_offset;
static uint8_t storage_temp_data[MAX_WRITE_SIZE];

static int64_t uptime_ms, utc_ms;
static bool rtc_is_valid(void) { return utc_ms != 0; }
static uint32_t get_utc_time(void) { return (uint32_t) (utc_ms / 1000); }
static int64_t k_uptime_get(void) { return uptime_ms; }

static bool sd_write_blocked, sd_write_paused, current_batch_loaded, current_batch_dirty, batch_sole_copy_pending;
static int64_t last_batch_activity_ms, batch_dirty_since_ms, batch_sole_copy_since_ms;
static uint32_t current_batch_packets, sd_write_drop_count, batch_live_session[36];
static uint16_t batch_live_index[36];
static uint8_t current_batch[RAW_BATCH_HEADER_BYTES + 36 * RAW_AUDIO_PACKET_BYTES];
static struct { uint64_t write_seq; } ring_state;
static char compat_current_name[1];
static int sd_msgq;

static void start_empty_batch(uint64_t seq) { (void) seq; current_batch_loaded = true; current_batch_packets = 0; }
static void sys_put_be32(uint32_t v, uint8_t *p) { p[0] = v >> 24; p[1] = v >> 16; p[2] = v >> 8; p[3] = v; }
static void format_timestamp_name(uint32_t t, char *out, size_t n) { (void) t; (void) out; (void) n; }
static uint32_t k_msgq_num_used_get(int *q) { (void) q; return 0; }
static void sd_set_io_low_power(bool on) { (void) on; }
static int flush_current_batch(bool sync)
{
    (void) sync;
    fwrite(current_batch + RAW_BATCH_HEADER_BYTES, RAW_AUDIO_PACKET_BYTES, current_batch_packets, stdout);
    current_batch_dirty = false;
    current_batch_packets = 0;
    return 0;
}

static uint32_t queue_record(const uint8_t *data, uint32_t length, uint32_t session, uint16_t boundary);

#ifdef CUSTODY
#include "custody.h"
static omi_live_pack_t live_pack;
static bool live_pack_ready;
static uint8_t storage_record_buf[MAX_WRITE_SIZE];
static int64_t last_pack_activity_ms;
static uint32_t last_pack_session;
static long omi_live_persist_records_dropped, omi_live_persist_records_queued;
static void atomic_inc(long *v) { ++*v; }
static long atomic_get(long *v) { return *v; }
static uint32_t sd_ring_write_record(const uint8_t *d, uint32_t n, uint32_t s, uint16_t b) { return queue_record(d, n, s, b); }
#else
static uint32_t write_to_file(uint8_t *data, uint32_t length) { return queue_record(data, length, 0, 0); }
#endif

#include "firmware_functions.inc"

static uint32_t queue_record(const uint8_t *data, uint32_t length, uint32_t session, uint16_t boundary)
{
    sd_req_t req = {0};
    memcpy(req.u.write.buf, data, length);
    req.u.write.len = length;
    req.u.write.live_session = session;
    req.u.write.live_index = boundary;
    process_write_data_req(&req);
    return length;
}

int main(void)
{
    uint8_t seconds[4];
    for (int op; (op = getchar()) != EOF;) {
        if (op == 'T') {
            if (fread(seconds, 1, 4, stdin) != 4) return 1;
            utc_ms = 1000LL * (seconds[0] | seconds[1] << 8 | seconds[2] << 16 | (uint32_t) seconds[3] << 24);
        } else if (op == 'F') {
            tx_buffer_size = (uint32_t) getchar();
            if (fread(tx_buffer + 2, 1, tx_buffer_size, stdin) != tx_buffer_size) return 1;
#ifdef CUSTODY
            write_to_storage(0, 0);
#else
            write_to_storage();
#endif
            uptime_ms += 20;
            if (utc_ms) utc_ms += 20;
#ifdef CUSTODY
        } else if (op == 'D') {
            storage_pack_drain();
#endif
        } else {
            return 1;
        }
    }
    flush_current_batch(true);
    return 0;
}
