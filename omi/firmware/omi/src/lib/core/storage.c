#include "storage.h"

#include <errno.h>
#include <string.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/l2cap.h>
#include <zephyr/bluetooth/services/bas.h>
#include <zephyr/bluetooth/uuid.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/sys/atomic.h>
#include <zephyr/sys/byteorder.h>

#include "custody.h"
#include "rtc.h"
#include "sd_card.h"
#include "transport.h"
#include "utils.h"
#ifndef Z_STUB_KERNEL_H
#include "wdog_supervisor_zephyr.h"
#else
static inline void omi_wdog_supervisor_register(int id, uint32_t timeout_ms)
{
    ARG_UNUSED(id);
    ARG_UNUSED(timeout_ms);
}
static inline void omi_wdog_supervisor_beat(int id)
{
    ARG_UNUSED(id);
}
#define OMI_WDOG_SUBSYS_STORAGE 2
#endif

LOG_MODULE_REGISTER(storage, CONFIG_LOG_DEFAULT_LEVEL);

#define CMD_STOP_SYNC 0x03
#define CMD_RING_INFO 0x10
#define CMD_RING_READ 0x11
#define CMD_RING_ADVANCE 0x12
#define CMD_RING_CLEAR 0x13
#define CMD_CUSTODY_ENABLE 0x14
#define CMD_RING_ADVANCE_ID 0x15

#define STORAGE_DEFERRED 0xFF

#define INVALID_COMMAND 6
#define STORAGE_NOT_READY 9
#define SEQ_OUT_OF_RANGE 10
#define RING_ID_MISMATCH 11

#define NOTIFY_ACK 0x01
#define NOTIFY_INFO 0x02
#define NOTIFY_DATA 0x03
#define NOTIFY_DONE 0x04
#define NOTIFY_READ_BEGIN 0x05
#define NOTIFY_LIVE_MARK 0x06

/* With nothing to do the worker sleeps until a command, a stop request or a
 * live mark wakes it. The timeouts only bound how stale the status
 * characteristic may get. It used to poll every millisecond while a phone was
 * connected, a thousand wakeups a second for the whole connection. */
#define STORAGE_IDLE_WAIT_MS_OFFLINE 2000
#define STORAGE_IDLE_WAIT_MS_CONNECTED 250
/* A request waiting on the card or on a notify buffer is retried at this pace. */
#define STORAGE_PENDING_POLL_MS 1
#define STORAGE_WRITE_NOTIFY_ATTR_IDX 2
#define STORAGE_STATUS_REFRESH_MS 250

#define STORAGE_CHUNK_COUNT 36U
#define STORAGE_BUFFER_SIZE (RAW_AUDIO_PACKET_BYTES * STORAGE_CHUNK_COUNT)
#define STORAGE_CONTROL_NOTIFY_SIZE 41
#define STORAGE_NOTIFY_VALUE_MAX_LEN ((CONFIG_BT_L2CAP_TX_MTU > 3U) ? (CONFIG_BT_L2CAP_TX_MTU - 3U) : 20U)

#define STORAGE_INFO_LEN 41U
#define STORAGE_INFO_MIN_ATT_MTU (STORAGE_INFO_LEN + 3U)

BUILD_ASSERT(STORAGE_NOTIFY_VALUE_MAX_LEN >= STORAGE_INFO_LEN, "control notify buffer cannot carry v1 INFO");

#define STORAGE_CMD_QUEUE_MSGS 8
#define STORAGE_MARK_QUEUE_MSGS 8

#define SYNC_SPEED_LOG_INTERVAL_MS (2 * 1000)

static void storage_config_changed_handler(const struct bt_gatt_attr *attr, uint16_t value);
static ssize_t storage_write_handler(struct bt_conn *conn,
                                     const struct bt_gatt_attr *attr,
                                     const void *buf,
                                     uint16_t len,
                                     uint16_t offset,
                                     uint8_t flags);
static ssize_t storage_read_characteristic(struct bt_conn *conn,
                                           const struct bt_gatt_attr *attr,
                                           void *buf,
                                           uint16_t len,
                                           uint16_t offset);

static struct bt_uuid_128 storage_service_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x30295780, 0x4301, 0xEABD, 0x2904, 0x2849ADFEAE43));
static struct bt_uuid_128 storage_write_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x30295781, 0x4301, 0xEABD, 0x2904, 0x2849ADFEAE43));
static struct bt_uuid_128 storage_read_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x30295782, 0x4301, 0xEABD, 0x2904, 0x2849ADFEAE43));

K_THREAD_STACK_DEFINE(storage_stack, 4096);
static struct k_thread storage_thread;

static struct bt_gatt_attr storage_service_attr[] = {
    BT_GATT_PRIMARY_SERVICE(&storage_service_uuid),
    BT_GATT_CHARACTERISTIC(&storage_write_uuid.uuid,
                           BT_GATT_CHRC_WRITE | BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_WRITE,
                           NULL,
                           storage_write_handler,
                           NULL),
    BT_GATT_CCC(storage_config_changed_handler, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),
    BT_GATT_CHARACTERISTIC(&storage_read_uuid.uuid,
                           BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_READ,
                           storage_read_characteristic,
                           NULL,
                           NULL),
    BT_GATT_CCC(storage_config_changed_handler, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),
};

struct bt_gatt_service storage_service = BT_GATT_SERVICE(storage_service_attr);

static uint8_t storage_buffer[STORAGE_BUFFER_SIZE];
static uint8_t data_notify_buf[STORAGE_NOTIFY_VALUE_MAX_LEN];
static uint8_t control_notify_buf[STORAGE_CONTROL_NOTIFY_SIZE];

bool storage_is_on = false;

struct storage_cmd {
    uint32_t epoch;
    uint32_t read_generation;
    uint8_t len;
    uint8_t data[17];
};

struct live_mark {
    uint64_t ring_id;
    uint64_t ring_seq;
    uint32_t session;
    uint16_t live_index;
};

K_MSGQ_DEFINE(storage_cmd_msgq, sizeof(struct storage_cmd), STORAGE_CMD_QUEUE_MSGS, 4);
K_MSGQ_DEFINE(live_mark_msgq, sizeof(struct live_mark), STORAGE_MARK_QUEUE_MSGS, 4);

static uint8_t info_requested;
static uint8_t read_request_pending;
/* STOP bypasses the command queue. Only READs submitted after the latest
 * STOP may start, including when the worker was waiting for the card. */
static atomic_t read_generation = ATOMIC_INIT(0);
static uint32_t worker_read_generation;

/* Given whenever there is new work for the storage worker. Never give it while
 * holding a spinlock. */
static K_SEM_DEFINE(storage_wake_sem, 0, 1);

static atomic_t custody_epoch = ATOMIC_INIT(0);
static atomic_t custody_granted_caps = ATOMIC_INIT(0);
static atomic_t custody_live_token = ATOMIC_INIT(0);
static struct k_spinlock custody_lock;
static uint32_t worker_seen_epoch;
static uint64_t cached_ring_id;

/* On connect the SD may still be remounting. Hold a sync request and wait up to
 * this long for the card to become ready, then read -- instead of replying
 * "not ready" (the app only triggers sync once, so it would give up). */
#define STORAGE_SD_READY_TIMEOUT_MS 5000
static int64_t info_deadline;
static int64_t read_deadline;

static uint64_t pending_start_seq;
static uint32_t pending_packet_count;

static bool transfer_active;
static bool read_begin_sent;
static bool done_pending;
static uint64_t transfer_start_seq;
static uint64_t current_read_seq;
static uint32_t remaining_packets;
static uint8_t transfer_end_status;

/* Bytes of audio queued to the BLE stack for the phone, counted when the
 * notify is accepted (the completion callback's user_data now carries the
 * TX permit generation, not a length). Telemetry only: freeing audio is
 * app-owned via the ADVANCE command, never implied by delivery. */
static atomic_t sync_queued_bytes = ATOMIC_INIT(0);

static atomic_t storage_status_used_bytes = ATOMIC_INIT(0);
static atomic_t storage_status_unread_packets = ATOMIC_INIT(0);
static atomic_t storage_status_free_bytes = ATOMIC_INIT(0);
static atomic_t storage_status_rtc_valid = ATOMIC_INIT(0);
static int64_t storage_status_refresh_deadline_ms;

typedef enum {
    SYNC_SPEED_MODE_NONE = 0,
    SYNC_SPEED_MODE_BLE,
} sync_speed_mode_t;

/* Sync-speed metering is purely a logging aid. Compile it out entirely when
 * logging is disabled (release build) so it costs nothing on the transfer hot
 * path. */
#if defined(CONFIG_LOG)
static sync_speed_mode_t sync_speed_mode = SYNC_SPEED_MODE_NONE;
static int64_t sync_speed_window_start_ms;
static uint64_t sync_speed_window_bytes;

static void sync_speed_reset(sync_speed_mode_t mode)
{
    sync_speed_mode = mode;
    sync_speed_window_start_ms = k_uptime_get();
    sync_speed_window_bytes = 0;
}

static void sync_speed_add_bytes(uint32_t bytes)
{
    if (sync_speed_mode == SYNC_SPEED_MODE_NONE || bytes == 0U) {
        return;
    }

    sync_speed_window_bytes += bytes;
    int64_t now = k_uptime_get();
    int64_t elapsed_ms = now - sync_speed_window_start_ms;

    if (elapsed_ms >= SYNC_SPEED_LOG_INTERVAL_MS) {
        uint64_t kbps = (sync_speed_window_bytes * 1000U) / (elapsed_ms * 1024U);
        LOG_INF("Sync speed (BLE): %u KB/s", (uint32_t) kbps);
        sync_speed_window_start_ms = now;
        sync_speed_window_bytes = 0;
    }
}
#else
static inline void sync_speed_reset(sync_speed_mode_t mode)
{
    ARG_UNUSED(mode);
}
static inline void sync_speed_add_bytes(uint32_t bytes)
{
    ARG_UNUSED(bytes);
}
#endif /* CONFIG_LOG */

static void storage_status_cache_set(const sd_ring_info_t *info)
{
    if (!info) {
        return;
    }

    uint64_t unread_packets = info->write_seq - info->read_seq;
    uint64_t used_bytes = unread_packets * RAW_AUDIO_PACKET_BYTES;
    uint64_t free_bytes = ((uint64_t) info->capacity_packets - unread_packets) * RAW_AUDIO_PACKET_BYTES;

    atomic_set(&storage_status_used_bytes, (atomic_val_t) MIN(used_bytes, (uint64_t) UINT32_MAX));
    atomic_set(&storage_status_unread_packets, (atomic_val_t) MIN(unread_packets, (uint64_t) UINT32_MAX));
    atomic_set(&storage_status_free_bytes, (atomic_val_t) MIN(free_bytes, (uint64_t) UINT32_MAX));
    atomic_set(&storage_status_rtc_valid, rtc_is_valid() ? 1 : 0);
    cached_ring_id = info->ring_id;
}

static void storage_status_cache_refresh(void)
{
    sd_ring_info_t info;

    /* Peek: a status poll must never write the card. sd_ring_get_info() flushes
     * the buffered batch, and this runs four times a second while connected. */
    if (sd_ring_peek_info(&info) == 0) {
        storage_status_cache_set(&info);
    }
}

static void storage_status_cache_maybe_refresh(bool force)
{
    int64_t now = k_uptime_get();

    if (!force && now < storage_status_refresh_deadline_ms) {
        return;
    }

    storage_status_refresh_deadline_ms = now + STORAGE_STATUS_REFRESH_MS;
    storage_status_cache_refresh();
}

static bool storage_notify_ready(struct bt_conn *conn)
{
    return conn &&
           bt_gatt_is_subscribed(conn, &storage_service.attrs[STORAGE_WRITE_NOTIFY_ATTR_IDX], BT_GATT_CCC_NOTIFY);
}

static int storage_notify(struct bt_conn *conn, const void *data, uint16_t len)
{
    if (!storage_notify_ready(conn)) {
        return -EAGAIN;
    }

    return bt_gatt_notify(conn, &storage_service.attrs[STORAGE_WRITE_NOTIFY_ATTR_IDX], data, len);
}

static bool storage_bound_epoch_current(uint32_t bound_epoch);

/* Acquire a short-lived bt_conn reference bound to bound_epoch so storage
 * never holds a connection slot across blocking SD I/O or idle sleeps. */
static struct bt_conn *storage_get_bound_conn(uint32_t bound_epoch)
{
    if (!storage_bound_epoch_current(bound_epoch)) {
        return NULL;
    }
    struct bt_conn *conn = get_current_connection_ref();
    if (!conn) {
        return NULL;
    }
    if (!storage_bound_epoch_current(bound_epoch)) {
        bt_conn_unref(conn);
        return NULL;
    }
    return conn;
}

static void storage_nomem_backoff(void)
{
#ifndef Z_STUB_KERNEL_H
    k_msleep(2);
#else
    k_yield();
#endif
}

/* Completion callback: a bulk DATA notification was sent, free its
 * generation-tagged permit. */
static void storage_data_tx_done(struct bt_conn *conn, void *user_data)
{
    ARG_UNUSED(conn);
    transport_bulk_tx_release_gen((uint32_t) (uintptr_t) user_data);
}

/* Send a bulk DATA notification through the shared TX throttle so the sync
 * stream never consumes the TX buffers reserved for short control notifications
 * (battery / charging / status). Returns 0 on success, -EAGAIN if unsubscribed,
 * -ECONNRESET if disconnected, -ENOMEM if no throttle slot / no buffer. */
static int storage_notify_data(struct bt_conn *conn, const void *data, uint16_t len)
{
    if (!storage_notify_ready(conn)) {
        return -EAGAIN;
    }

    uint32_t tx_gen = 0U;
    int acq = transport_bulk_tx_acquire_gen(K_MSEC(200), &tx_gen);
    if (acq == -ECONNRESET) {
        return -ECONNRESET;
    }
    if (acq != 0) {
        return -ENOMEM;
    }

    struct bt_gatt_notify_params params = {
        .attr = &storage_service.attrs[STORAGE_WRITE_NOTIFY_ATTR_IDX],
        .data = data,
        .len = len,
        .func = storage_data_tx_done,
        .user_data = (void *) (uintptr_t) tx_gen,
    };

    int err = bt_gatt_notify_cb(conn, &params);
    if (err) {
        /* Callback will not fire -> release the permit we just took. */
        transport_bulk_tx_release_gen(tx_gen);
    } else if (len > 0U) {
        atomic_add(&sync_queued_bytes, (atomic_val_t) (len - 1U));
    }
    return err;
}

static void storage_config_changed_handler(const struct bt_gatt_attr *attr, uint16_t value)
{
    ARG_UNUSED(attr);

    storage_is_on = true;
    if (value == BT_GATT_CCC_NOTIFY) {
        LOG_INF("Client subscribed for storage notifications");
    } else if (value == 0) {
        LOG_INF("Client unsubscribed from storage notifications");
    } else {
        LOG_ERR("Invalid storage CCC value: %u", value);
    }
}

static uint8_t storage_status_from_error(int err, uint8_t fallback_status)
{
    switch (err) {
    case -ERANGE:
        return SEQ_OUT_OF_RANGE;
    case -ESTALE:
        return RING_ID_MISMATCH;
    case -ETIMEDOUT:
    case -EBUSY:
    case -ECANCELED:
    case -EAGAIN:
        return STORAGE_NOT_READY;
    default:
        return fallback_status;
    }
}

static uint16_t get_ble_data_chunk_size(struct bt_conn *conn)
{
    uint16_t att_payload = 20;

    if (conn) {
        uint16_t mtu = bt_gatt_get_mtu(conn);
        if (mtu > 3U) {
            att_payload = mtu - 3U;
        }
    }

    if (att_payload <= 1U) {
        return 20;
    }

    return att_payload - 1U;
}

static int send_ack(struct bt_conn *conn, uint8_t status)
{
    uint8_t ack[2] = {NOTIFY_ACK, status};
    return storage_notify(conn, ack, sizeof(ack));
}

static int send_ack_retry(struct bt_conn *conn, uint8_t status)
{
    for (int i = 0; i < 4; i++) {
        int ret = send_ack(conn, status);
        if (ret != -ENOMEM) {
            return ret;
        }
        k_yield();
    }
    return -ENOMEM;
}

static int send_done(struct bt_conn *conn, uint8_t status, uint64_t next_seq)
{
    control_notify_buf[0] = NOTIFY_DONE;
    control_notify_buf[1] = status;
    sys_put_be64(next_seq, control_notify_buf + 2);
    return storage_notify(conn, control_notify_buf, 10);
}

static int send_ring_info_response(uint32_t bound_epoch)
{
    sd_ring_info_t info;
    int ret = sd_ring_get_info(&info);
    struct bt_conn *conn = storage_get_bound_conn(bound_epoch);
    if (!conn) {
        return -EAGAIN;
    }
    if (ret < 0) {
        int ack_err = send_ack(conn, storage_status_from_error(ret, STORAGE_NOT_READY));
        bt_conn_unref(conn);
        return ack_err;
    }

    storage_status_cache_set(&info);

    control_notify_buf[0] = NOTIFY_INFO;
    sys_put_be64(info.read_seq, control_notify_buf + 1);
    sys_put_be64(info.write_seq, control_notify_buf + 9);
    sys_put_be32(info.capacity_packets, control_notify_buf + 17);
    sys_put_be64(info.dropped_packets, control_notify_buf + 21);
    sys_put_be16(RAW_AUDIO_PACKET_BYTES, control_notify_buf + 29);
    control_notify_buf[31] = OMI_CAP_SUPPORTED_MASK;
    control_notify_buf[32] = OMI_CUSTODY_VERSION;
    sys_put_be64(info.ring_id, control_notify_buf + 33);
    int notify_err = storage_notify(conn, control_notify_buf, STORAGE_INFO_LEN);
    bt_conn_unref(conn);
    return notify_err;
}

static void reset_transfer_state(struct bt_conn *conn)
{
    if (transfer_active) {
        transport_set_bulk_sync(conn, false);
    }
    transfer_active = false;
    read_begin_sent = false;
    done_pending = false;
    transfer_start_seq = 0;
    current_read_seq = 0;
    remaining_packets = 0;
    transfer_end_status = 0;
    atomic_set(&sync_queued_bytes, 0);
}

void storage_connection_changed(void)
{
    k_spinlock_key_t key = k_spin_lock(&custody_lock);
    atomic_set(&custody_granted_caps, 0);
    uint32_t next = (uint32_t) atomic_inc(&custody_epoch) + 1U;
    if (next == 0U) {
        next = (uint32_t) atomic_inc(&custody_epoch) + 1U;
    }
    k_spin_unlock(&custody_lock, key);
    k_sem_give(&storage_wake_sem);
}

uint32_t storage_live_session(void)
{
    k_spinlock_key_t key = k_spin_lock(&custody_lock);
    uint32_t token = ((atomic_get(&custody_granted_caps) & OMI_CAP_LIVE_PERSIST) != 0)
                         ? (uint32_t) atomic_get(&custody_live_token)
                         : 0U;
    k_spin_unlock(&custody_lock, key);
    return token;
}

static bool storage_bound_epoch_current(uint32_t bound_epoch)
{
    return bound_epoch == (uint32_t) atomic_get(&custody_epoch);
}

void storage_queue_live_mark(uint64_t ring_id, uint64_t ring_seq, uint16_t live_index, uint32_t session)
{
    struct live_mark mark = {
        .ring_id = ring_id,
        .ring_seq = ring_seq,
        .session = session,
        .live_index = live_index,
    };

    if (k_msgq_put(&live_mark_msgq, &mark, K_NO_WAIT) == 0) {
        k_sem_give(&storage_wake_sem);
    }
}

bool storage_transfer_active(void)
{
    return transfer_active;
}

static void stop_transfer_for_epoch(uint32_t bound_epoch)
{
    if (!transfer_active) {
        reset_transfer_state(NULL);
        return;
    }
    struct bt_conn *conn = storage_get_bound_conn(bound_epoch);
    reset_transfer_state(conn);
    if (conn) {
        bt_conn_unref(conn);
    }
}

static bool consume_stop_request(uint32_t bound_epoch)
{
    uint32_t generation = (uint32_t) atomic_get(&read_generation);
    if (generation == worker_read_generation) {
        return false;
    }

    worker_read_generation = generation;
    read_request_pending = 0;
    read_deadline = 0;
    stop_transfer_for_epoch(bound_epoch);
    return true;
}

static int start_pending_read(uint32_t bound_epoch)
{
    sd_ring_info_t info;
    int ret = sd_ring_get_info(&info);
    struct bt_conn *conn = storage_get_bound_conn(bound_epoch);
    if (!conn) {
        return 0;
    }
    if (ret < 0) {
        int ack_err = send_ack(conn, storage_status_from_error(ret, STORAGE_NOT_READY));
        bt_conn_unref(conn);
        return ack_err;
    }

    if (pending_start_seq < info.read_seq || pending_start_seq > info.write_seq) {
        int ack_err = send_ack(conn, SEQ_OUT_OF_RANGE);
        bt_conn_unref(conn);
        return ack_err;
    }

    storage_status_cache_set(&info);

    uint64_t available_packets = info.write_seq - pending_start_seq;
    uint32_t requested_packets = pending_packet_count;
    if (requested_packets == 0U || (uint64_t) requested_packets > available_packets) {
        requested_packets = (available_packets > UINT32_MAX) ? UINT32_MAX : (uint32_t) available_packets;
    }

    transfer_active = true;
    read_begin_sent = false;
    done_pending = false;
    transfer_start_seq = pending_start_seq;
    current_read_seq = pending_start_seq;
    remaining_packets = requested_packets;
    if (remaining_packets != 0U) {
        transport_set_bulk_sync(conn, true);
    }
    bt_conn_unref(conn);
    transfer_end_status = 0;
    atomic_set(&sync_queued_bytes, 0);
    sync_speed_reset(SYNC_SPEED_MODE_NONE);

    return 0;
}

static void storage_exec_cmd(const struct storage_cmd *cmd, uint32_t bound_epoch)
{
    if (!cmd || cmd->len == 0U) {
        return;
    }

    if (cmd->epoch != bound_epoch || !storage_bound_epoch_current(bound_epoch)) {
        return;
    }

    const uint8_t opcode = cmd->data[0];

    switch (opcode) {
    case CMD_RING_INFO:
        info_requested = 1;
        break;

    case CMD_RING_READ:
        consume_stop_request(bound_epoch);
        if (cmd->read_generation != worker_read_generation) {
            break;
        }
        if (transfer_active || read_request_pending) {
            struct bt_conn *conn = storage_get_bound_conn(bound_epoch);
            if (conn) {
                (void) send_ack_retry(conn, STORAGE_NOT_READY);
                bt_conn_unref(conn);
            }
            break;
        }
        pending_start_seq = sys_get_be64(cmd->data + 1);
        pending_packet_count = (cmd->len == 13U) ? sys_get_be32(cmd->data + 9) : 0U;
        read_request_pending = 1;
        break;

    case CMD_RING_ADVANCE: {
        uint64_t seq = sys_get_be64(cmd->data + 1);
        int ret = sd_ring_advance(seq);
        if (ret >= 0) {
            storage_status_cache_maybe_refresh(true);
        }
        struct bt_conn *conn = storage_get_bound_conn(bound_epoch);
        if (conn) {
            (void) send_ack_retry(conn, ret < 0 ? storage_status_from_error(ret, STORAGE_NOT_READY) : 0);
            bt_conn_unref(conn);
        }
        break;
    }

    case CMD_RING_ADVANCE_ID: {
        uint64_t ring_id = sys_get_be64(cmd->data + 1);
        uint64_t seq = sys_get_be64(cmd->data + 9);
        int ret = sd_ring_advance_id(ring_id, seq);
        if (ret >= 0) {
            storage_status_cache_maybe_refresh(true);
        }
        struct bt_conn *conn = storage_get_bound_conn(bound_epoch);
        if (conn) {
            (void) send_ack_retry(conn, ret < 0 ? storage_status_from_error(ret, STORAGE_NOT_READY) : 0);
            bt_conn_unref(conn);
        }
        break;
    }

    case CMD_RING_CLEAR: {
        stop_transfer_for_epoch(bound_epoch);
        int ret = sd_ring_clear();
        storage_status_cache_maybe_refresh(true);
        struct bt_conn *conn = storage_get_bound_conn(bound_epoch);
        if (conn) {
            (void) send_ack_retry(conn, ret < 0 ? storage_status_from_error(ret, STORAGE_NOT_READY) : 0);
            bt_conn_unref(conn);
        }
        break;
    }

    case CMD_CUSTODY_ENABLE: {
        if (cmd->len != 3U || cmd->data[1] != OMI_CUSTODY_VERSION) {
            struct bt_conn *conn = storage_get_bound_conn(bound_epoch);
            if (conn) {
                (void) send_ack_retry(conn, INVALID_COMMAND);
                bt_conn_unref(conn);
            }
            break;
        }
        uint8_t granted = cmd->data[2] & OMI_CAP_SUPPORTED_MASK;
        k_spinlock_key_t key = k_spin_lock(&custody_lock);
        bool still_bound = (bound_epoch == (uint32_t) atomic_get(&custody_epoch));
        if (still_bound) {
            uint32_t token = (uint32_t) atomic_inc(&custody_live_token) + 1U;
            if (token == 0U) {
                token = (uint32_t) atomic_inc(&custody_live_token) + 1U;
            }
            atomic_set(&custody_granted_caps, granted & OMI_CAP_LIVE_PERSIST);
        }
        k_spin_unlock(&custody_lock, key);
        if (!still_bound) {
            break;
        }
        struct bt_conn *conn = storage_get_bound_conn(bound_epoch);
        if (conn) {
            uint8_t ack[3] = {NOTIFY_ACK, 0, granted};
            (void) storage_notify(conn, ack, sizeof(ack));
            bt_conn_unref(conn);
        }
        break;
    }

    default: {
        struct bt_conn *conn = storage_get_bound_conn(bound_epoch);
        if (conn) {
            (void) send_ack_retry(conn, INVALID_COMMAND);
            bt_conn_unref(conn);
        }
        break;
    }
    }
}

static void storage_drain_commands(uint32_t bound_epoch)
{
    struct storage_cmd cmd;

    while (1) {
        if (!storage_bound_epoch_current(bound_epoch)) {
            return;
        }
        if (k_msgq_get(&storage_cmd_msgq, &cmd, K_NO_WAIT) != 0) {
            return;
        }
        omi_wdog_supervisor_beat(OMI_WDOG_SUBSYS_STORAGE);
        storage_exec_cmd(&cmd, bound_epoch);
    }
}

static void storage_drain_live_marks(uint32_t bound_epoch)
{
    struct live_mark mark;

    while (1) {
        if (!storage_bound_epoch_current(bound_epoch)) {
            return;
        }
        if (k_msgq_get(&live_mark_msgq, &mark, K_NO_WAIT) != 0) {
            return;
        }
        if (mark.session == 0U || mark.session != storage_live_session()) {
            continue;
        }
        if (mark.ring_id == 0U || mark.ring_id != cached_ring_id) {
            continue;
        }

        struct bt_conn *conn = storage_get_bound_conn(bound_epoch);
        if (!conn) {
            continue;
        }
        control_notify_buf[0] = NOTIFY_LIVE_MARK;
        sys_put_be64(mark.ring_id, control_notify_buf + 1);
        sys_put_be64(mark.ring_seq, control_notify_buf + 9);
        sys_put_be16(mark.live_index, control_notify_buf + 17);
        (void) storage_notify(conn, control_notify_buf, 19);
        bt_conn_unref(conn);
    }
}

static void write_to_gatt(uint32_t bound_epoch)
{
    if (!transfer_active || done_pending) {
        return;
    }

    if (consume_stop_request(bound_epoch)) {
        return;
    }

    if (!storage_bound_epoch_current(bound_epoch)) {
        reset_transfer_state(NULL);
        return;
    }

    if (!read_begin_sent) {
        struct bt_conn *conn = storage_get_bound_conn(bound_epoch);
        if (!conn) {
            reset_transfer_state(NULL);
            return;
        }
        control_notify_buf[0] = NOTIFY_READ_BEGIN;
        sys_put_be64(transfer_start_seq, control_notify_buf + 1);
        sys_put_be32(remaining_packets, control_notify_buf + 9);

        int err = storage_notify(conn, control_notify_buf, 13);
        if (err == -ENOMEM) {
            bt_conn_unref(conn);
            storage_nomem_backoff();
            consume_stop_request(bound_epoch);
            return;
        }
        if (err == -EAGAIN) {
            reset_transfer_state(conn);
            bt_conn_unref(conn);
            return;
        }
        bt_conn_unref(conn);
        if (err) {
            transfer_end_status = storage_status_from_error(err, STORAGE_NOT_READY);
            done_pending = true;
            remaining_packets = 0;
            return;
        }

        read_begin_sent = true;
    }

    if (remaining_packets == 0U) {
        done_pending = true;
        return;
    }

#if defined(CONFIG_LOG)
    if (sync_speed_mode != SYNC_SPEED_MODE_BLE) {
        sync_speed_reset(SYNC_SPEED_MODE_BLE);
    }
#endif

    /* Perform the blocking SD read with NO bt_conn reference held so a
     * mid-read BLE disconnect can recycle the sole connection slot at once. */
    uint32_t packets_to_read = MIN(remaining_packets, (uint32_t) STORAGE_CHUNK_COUNT);
    uint32_t bytes_read = 0;
    uint32_t packets_read = 0;
    int ret = sd_ring_read(
        current_read_seq, storage_buffer, packets_to_read * RAW_AUDIO_PACKET_BYTES, &bytes_read, &packets_read);
    if (ret < 0) {
        transfer_end_status = storage_status_from_error(ret, STORAGE_NOT_READY);
        done_pending = true;
        remaining_packets = 0;
        return;
    }
    if (packets_read == 0U || bytes_read == 0U) {
        done_pending = true;
        remaining_packets = 0;
        return;
    }

    uint32_t bytes_sent = 0;
    while (bytes_sent < bytes_read) {
        if (!storage_bound_epoch_current(bound_epoch)) {
            reset_transfer_state(NULL);
            return;
        }
        if (consume_stop_request(bound_epoch)) {
            return;
        }

        struct bt_conn *conn = storage_get_bound_conn(bound_epoch);
        if (!conn) {
            reset_transfer_state(NULL);
            return;
        }

        uint16_t ble_chunk = get_ble_data_chunk_size(conn);
        uint32_t payload = MIN(bytes_read - bytes_sent, (uint32_t) ble_chunk);
        data_notify_buf[0] = NOTIFY_DATA;
        memcpy(data_notify_buf + 1, storage_buffer + bytes_sent, payload);

        int err = storage_notify_data(conn, data_notify_buf, payload + 1U);
        if (err == -ENOMEM) {
            bt_conn_unref(conn);
            storage_nomem_backoff();
            if (consume_stop_request(bound_epoch)) {
                return;
            }
            storage_drain_commands(bound_epoch);
            if (!transfer_active) {
                return;
            }
            continue;
        }
        if (err == -EAGAIN || err == -ECONNRESET) {
            reset_transfer_state(conn);
            bt_conn_unref(conn);
            return;
        }
        bt_conn_unref(conn);
        if (err) {
            transfer_end_status = storage_status_from_error(err, STORAGE_NOT_READY);
            done_pending = true;
            remaining_packets = 0;
            return;
        }

        bytes_sent += payload;
        sync_speed_add_bytes(payload);
        omi_wdog_supervisor_beat(OMI_WDOG_SUBSYS_STORAGE);
    }

    current_read_seq += packets_read;
    remaining_packets -= packets_read;

    /* Periodic status refresh so the app sees read progress between INFO polls. */
    storage_status_cache_maybe_refresh(false);

    if (remaining_packets == 0U) {
        done_pending = true;
    }
}

static ssize_t storage_read_characteristic(struct bt_conn *conn,
                                           const struct bt_gatt_attr *attr,
                                           void *buf,
                                           uint16_t len,
                                           uint16_t offset)
{
    uint32_t payload[4] = {
        (uint32_t) atomic_get(&storage_status_used_bytes),
        (uint32_t) atomic_get(&storage_status_unread_packets),
        (uint32_t) atomic_get(&storage_status_free_bytes),
        (uint32_t) atomic_get(&storage_status_rtc_valid),
    };

    return bt_gatt_attr_read(conn, attr, buf, len, offset, payload, sizeof(payload));
}

static uint8_t parse_storage_command(void *buf, uint16_t len, uint32_t epoch)
{
    if (len < 1U) {
        return INVALID_COMMAND;
    }

    const uint8_t *bytes = buf;
    const uint8_t command = bytes[0];

    uint16_t expected = 0;
    switch (command) {
    case CMD_RING_INFO:
    case CMD_RING_CLEAR:
        expected = (len >= 1U) ? len : 0;
        break;
    case CMD_RING_READ:
        expected = (len == 9U || len == 13U) ? len : 0;
        break;
    case CMD_RING_ADVANCE:
        expected = 9;
        break;
    case CMD_CUSTODY_ENABLE:
        expected = 3;
        break;
    case CMD_RING_ADVANCE_ID:
        expected = 17;
        break;
    case CMD_STOP_SYNC:
        atomic_inc(&read_generation);
        k_sem_give(&storage_wake_sem);
        return 0;
    default:
        return INVALID_COMMAND;
    }

    if (expected == 0U || len != expected) {
        return INVALID_COMMAND;
    }

    struct storage_cmd cmd = {0};
    cmd.epoch = epoch;
    cmd.read_generation = (uint32_t) atomic_get(&read_generation);
    cmd.len = (uint8_t) MIN(len, (uint16_t) sizeof(cmd.data));
    memcpy(cmd.data, bytes, MIN(len, (uint16_t) sizeof(cmd.data)));

    if (k_msgq_put(&storage_cmd_msgq, &cmd, K_NO_WAIT) != 0) {
        return STORAGE_NOT_READY;
    }
    k_sem_give(&storage_wake_sem);

    return STORAGE_DEFERRED;
}

static ssize_t storage_write_handler(struct bt_conn *conn,
                                     const struct bt_gatt_attr *attr,
                                     const void *buf,
                                     uint16_t len,
                                     uint16_t offset,
                                     uint8_t flags)
{
    ARG_UNUSED(attr);
    ARG_UNUSED(offset);
    ARG_UNUSED(flags);

    if (len < 1U) {
        (void) send_ack(conn, INVALID_COMMAND);
        return len;
    }

    uint32_t epoch = (uint32_t) atomic_get(&custody_epoch);
    struct bt_conn *held = get_current_connection_ref();
    if (held == NULL || held != conn || epoch != (uint32_t) atomic_get(&custody_epoch)) {
        if (held != NULL) {
            bt_conn_unref(held);
        }
        return len;
    }
    bt_conn_unref(held);

    uint8_t result = parse_storage_command((void *) buf, len, epoch);
    if (result != STORAGE_DEFERRED) {
        (void) send_ack(conn, result);
    }

    return len;
}

static void storage_iteration(void)
{
    omi_wdog_supervisor_beat(OMI_WDOG_SUBSYS_STORAGE);

    uint32_t epoch = (uint32_t) atomic_get(&custody_epoch);
    struct bt_conn *probe = get_current_connection_ref();
    bool has_conn = (probe != NULL);
    uint16_t probe_mtu = probe ? bt_gatt_get_mtu(probe) : 0U;
    if (probe) {
        bt_conn_unref(probe);
    }
    if (epoch != (uint32_t) atomic_get(&custody_epoch)) {
        reset_transfer_state(NULL);
        k_yield();
        return;
    }

    if (epoch != worker_seen_epoch) {
        worker_seen_epoch = epoch;
        reset_transfer_state(NULL);
        worker_read_generation = (uint32_t) atomic_get(&read_generation);
        info_requested = 0;
        read_request_pending = 0;
        info_deadline = 0;
        read_deadline = 0;
        storage_status_cache_maybe_refresh(true);
    }

    if (consume_stop_request(epoch)) {
        storage_status_cache_maybe_refresh(true);
    }

    if (has_conn) {
        storage_drain_commands(epoch);
        storage_drain_live_marks(epoch);
    }

    if (info_requested) {
        if (!has_conn || epoch != (uint32_t) atomic_get(&custody_epoch)) {
            info_requested = 0;
            info_deadline = 0;
        } else {
            bool ready = sd_is_ready() && probe_mtu >= STORAGE_INFO_MIN_ATT_MTU;
            if (ready) {
                int err = send_ring_info_response(epoch);
                if (err == -ENOMEM) {
                    storage_nomem_backoff();
                } else {
                    info_requested = 0;
                    info_deadline = 0;
                }
            } else {
                /* SD still remounting after connect: wait for it, up to timeout. */
                if (info_deadline == 0) {
                    info_deadline = k_uptime_get() + STORAGE_SD_READY_TIMEOUT_MS;
                } else if (k_uptime_get() >= info_deadline) {
                    struct bt_conn *conn = storage_get_bound_conn(epoch);
                    if (conn) {
                        (void) send_ack(conn, STORAGE_NOT_READY);
                        bt_conn_unref(conn);
                    }
                    info_requested = 0;
                    info_deadline = 0;
                }
            }
        }
    }

    if (read_request_pending && !consume_stop_request(epoch)) {
        if (!has_conn || epoch != (uint32_t) atomic_get(&custody_epoch)) {
            read_request_pending = 0;
            read_deadline = 0;
        } else if (sd_is_ready()) {
            int ret = start_pending_read(epoch);
            if (ret == -ENOMEM) {
                /* Keep the pending read until the error ACK succeeds or expires. */
                storage_nomem_backoff();
                if (read_deadline == 0) {
                    read_deadline = k_uptime_get() + STORAGE_SD_READY_TIMEOUT_MS;
                } else if (k_uptime_get() >= read_deadline) {
                    read_request_pending = 0;
                    read_deadline = 0;
                }
            } else {
                read_request_pending = 0;
                read_deadline = 0;
            }
        } else {
            if (read_deadline == 0) {
                read_deadline = k_uptime_get() + STORAGE_SD_READY_TIMEOUT_MS;
            } else if (k_uptime_get() >= read_deadline) {
                struct bt_conn *conn = storage_get_bound_conn(epoch);
                if (conn) {
                    (void) send_ack(conn, STORAGE_NOT_READY);
                    bt_conn_unref(conn);
                }
                read_request_pending = 0;
                read_deadline = 0;
            }
        }
    }

    if (transfer_active) {
        if (!has_conn || epoch != (uint32_t) atomic_get(&custody_epoch)) {
            /* Link dropped mid-sync: stop the transfer; reclaim stays app-owned. */
            reset_transfer_state(NULL);
        } else if (done_pending) {
            struct bt_conn *conn = storage_get_bound_conn(epoch);
            if (!conn) {
                reset_transfer_state(NULL);
            } else {
                int err = send_done(conn, transfer_end_status, current_read_seq);
                if (err == -ENOMEM) {
                    bt_conn_unref(conn);
                    storage_nomem_backoff();
                    storage_drain_commands(epoch);
                } else {
                    reset_transfer_state(conn);
                    bt_conn_unref(conn);
                }
            }
        } else {
            write_to_gatt(epoch);
        }
    }

    if (transfer_active) {
        k_yield();
    } else {
        if (has_conn) {
            storage_status_cache_maybe_refresh(false);
        }
        if (info_requested || read_request_pending) {
            k_msleep(STORAGE_PENDING_POLL_MS);
        } else {
            uint32_t idle_wait_ms = has_conn ? STORAGE_IDLE_WAIT_MS_CONNECTED : STORAGE_IDLE_WAIT_MS_OFFLINE;
            (void) k_sem_take(&storage_wake_sem, K_MSEC(idle_wait_ms));
        }
    }
}

static void storage_write(void)
{
    omi_wdog_supervisor_register(OMI_WDOG_SUBSYS_STORAGE, 25000U);
    while (1) {
        storage_iteration();
    }
}

int storage_init()
{
    k_thread_create(&storage_thread,
                    storage_stack,
                    K_THREAD_STACK_SIZEOF(storage_stack),
                    (k_thread_entry_t) storage_write,
                    NULL,
                    NULL,
                    NULL,
                    K_PRIO_PREEMPT(7),
                    0,
                    K_NO_WAIT);
    return 0;
}