/* Deterministic scheduling of the production storage owner and BLE mailbox.
 * A blocked notify retains its copy until we inject its late completion. */
#include <assert.h>
#include <string.h>

#include "custody.h"
#define MAX_WRITE_SIZE 440
#define CODEC_OUTPUT_MAX_BYTES 160
#define RING_BUFFER_HEADER_SIZE 6
#define CONFIG_OMI_ENABLE_OFFLINE_STORAGE 1
#define BUILD_ASSERT _Static_assert
#define LOG_WRN(...)
#define K_NO_WAIT 0
#define K_MSEC(x) (x)
#define atomic_t int
#define ATOMIC_INIT(x) (x)
#define atomic_inc(p) (++*(p))
#define atomic_clear(p) (*(p) = 0)
#define atomic_set(p, v) (*(p) = (v))
#define bt_conn_ref(c) (c)
#define is_sd_on() true
#define storage_live_session() session
#define capture_mute_should_capture() (!muted)
#define transport_audio_streaming(c) (subscribed && !muted)
#define current_mtu 100
#define MINIMAL_PACKET_SIZE 80
#define bt_gatt_is_subscribed(...) subscribed
#define button_audio_frame(c, n, sent, b) (reported = (sent))
static bool reported;
#define omi_diagnostics_inc_ble_tx_drop()
#define ring_buf_size_get(r) (simulated_backlog ? 8 * sizeof(storage_frame) : 0)
#define k_uptime_get() (ordinal * 20)
struct bt_conn {
    int dummy;
};
static uint8_t storage_frame[166], tx_buffer[166];
static uint32_t storage_frame_size = 80, tx_buffer_size, ordinal, expected, session = 1, records;
static uint16_t packet_next_index;
static bool muted, subscribed = true, simulated_backlog, storage_full_warned, blocked, failed, withdraw, reconnect,
                   mute_now;
static int audio_done, audio_request, audio_expired;
static bool audio_sent, audio_outstanding;
static struct bt_conn *audio_conn;
static uint32_t proof[1024];

static int sd_ring_write_record(uint8_t *data, unsigned size, uint32_t live, uint16_t boundary)
{
    uint32_t common = 0;
    for (unsigned i = 0; i < size && data[i]; i += 81) {
        uint32_t n;
        assert(data[i] == 80);
        memcpy(&n, data + i + 1, sizeof(n));
        assert(n == expected++);
        if (!i)
            common = proof[n];
        if (common != proof[n])
            common = 0;
    }
    assert(live == common);
    if (live)
        assert(boundary == expected);
    records++;
    return size;
}

#include "rf_pack.inc"

static void k_sem_give(int *sem)
{
    assert(sem == &audio_request && !audio_done);
    assert(live_pack.offset && !live_pack.record_session);
    assert(tx_buffer_size == 80 && !memcmp(tx_buffer, storage_frame, 86));
    if (blocked)
        return;
    if (withdraw)
        subscribed = false;
    if (reconnect)
        session++;
    if (mute_now)
        muted = true;
    packet_next_index = ordinal + 1;
    audio_sent = !failed;
    audio_done = 1;
}

static int k_sem_take(int *sem, int timeout)
{
    assert(sem == &audio_done);
    assert(timeout == 0 || timeout == (simulated_backlog ? 10 : 100));
    if (!audio_done)
        return -1;
    audio_done = 0;
    return 0;
}

static bool send_storage_frame(struct bt_conn *conn, uint16_t *boundary);
#include "rf_frame.inc"
#include "rf_send.inc"

static void frame(bool delivered)
{
    struct bt_conn link, *conn = &link;

    memcpy(storage_frame + 6, &ordinal, sizeof(ordinal));
    proof[ordinal] = delivered ? session : 0;
    push_storage_frame(conn);
    assert(reported == (delivered || reconnect));
    if (!muted)
        ordinal++;
}

static void stall(unsigned count, bool disconnect)
{
    blocked = true;
    for (unsigned i = 0; i < count; ++i) {
        simulated_backlog = i >= 8;
        frame(false);
        assert(audio_expired && audio_outstanding);
    }
    if (disconnect) {
        session = 0;
        subscribed = false;
        frame(false);
        session = 2;
        subscribed = true;
    }
    audio_done = 1;
    audio_sent = true;
    blocked = false;
    failed = true;
    frame(false); /* stale success cannot mask a failed new notify */
    failed = simulated_backlog = false;
    frame(true);
}

int main(void)
{
    for (int i = 0; i < 200; ++i)
        frame(true);
    storage_pack_drain();
    assert(records == 40 && expected == 200);
    /* Interleave a backlog drain taking all permits with successful
     * audio sends. Force short waits once the producer is eight ahead. */
    simulated_backlog = true;
    for (int i = 0; i < 100; ++i) {
        failed = i % 3 == 0;
        frame(!failed);
    }
    failed = simulated_backlog = false;
    stall(150, false);
    stall(300, true);
    withdraw = true;
    frame(false);
    withdraw = false;
    frame(false);
    subscribed = true;
    reconnect = true;
    frame(false);
    reconnect = false;
    mute_now = true;
    frame(false);
    frame(false);
    muted = mute_now = false;
    frame(true);
    storage_pack_drain();
    assert(expected == ordinal);
}
