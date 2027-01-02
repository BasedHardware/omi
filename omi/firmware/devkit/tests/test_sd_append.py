"""Host tests for the DevKit path, append and packet packing code."""

import os
from pathlib import Path
import shlex
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1] / "src"
sd = (ROOT / "sdcard.c").read_text()
tx = (ROOT / "transport.c").read_text()


def section(source, start, end):
    begin = source.index(start)
    return source[begin:source.index(end, begin)]


source = r"""
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <sys/types.h>
#define FS_O_TRUNC 16
#define FS_O_READ 8
#define FS_O_WRITE 1
#define FS_O_CREATE 2
#define FS_O_APPEND 4
#define LOG_ERR(...) ((void)0)
struct fs_file_t { int unused; };
struct fs_dirent { int unused; };
static int fs_stat(const char *path, struct fs_dirent *entry) {
    assert(strcmp(path, "/SD:/audio/a01.txt") == 0);
    return 0;
}
static char current_full_path[32], write_buffer[32];
static const char *disk_mount_pt = "/SD:/";
static int open_rc, close_rc, closes, opens, limit = 440, fail_after = -1;
static unsigned char file[2000];
static size_t used;
static void fs_file_t_init(struct fs_file_t *f) { (void)f; }
static int fs_open(struct fs_file_t *f, const char *path, int flags) {
    opens++;
    if (!strcmp(path, "/SD:/info.txt")) {
        assert(flags == FS_O_READ || flags == (FS_O_WRITE | FS_O_CREATE | FS_O_TRUNC));
        if (!open_rc && (flags & FS_O_TRUNC)) used = 0;
        return open_rc;
    }
    assert(flags == (FS_O_WRITE | FS_O_CREATE) || flags == (FS_O_WRITE | FS_O_APPEND));
    assert(strcmp(path, "/SD:/audio/a01.txt") == 0);
    return open_rc;
}
static int fs_close(struct fs_file_t *f) { closes++; return close_rc; }
static ssize_t fs_write(struct fs_file_t *f, const void *p, size_t n) {
    if ((int)used == fail_after) return -ENOSPC;
    if (n > (size_t)limit) n = limit;
    assert(used + n <= sizeof(file));
    memcpy(file + used, p, n);
    used += n;
    return n;
}
#define LOG_PRINTK(...) ((void)0)
#define K_FOREVER 0
#define K_MSEC(x) (x)
static int write_sdcard_mutex, pusher_wake_sem, wakes, locked;
static uint8_t file_count = 2;
static void k_mutex_lock(int *mutex, int timeout) { assert(!locked); locked = 1; }
static void k_mutex_unlock(int *mutex) { assert(locked); locked = 0; }
static int fs_unlink(const char *path) { assert(locked); return 0; }
static int fs_mkdir(const char *path) { assert(locked); return 0; }
static void k_msleep(int ms) {}
static void k_sleep(int ms) {}
static void k_sem_give(int *sem) { assert(sem == &pusher_wake_sem); wakes++; }
static uint32_t file_num_array[2], audio_size;
static uint32_t get_file_size(uint8_t num) { assert(num == 1); return audio_size; }
static int read_rc = 4;
static ssize_t fs_read(struct fs_file_t *f, void *p, size_t n) {
    assert(n == 4);
    int count = read_rc > (int)used ? (int)used : read_rc;
    if (count > 0) memcpy(p, file, count);
    return count;
}
static void sys_put_le32(uint32_t v, uint8_t *p) {
    for (int i = 0; i < 4; ++i) p[i] = v >> (8 * i);
}
static uint32_t sys_get_le32(const uint8_t *p) {
    return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24;
}
"""
config = (ROOT / "config.h").read_text()
source += section(config, "#define NETWORK_RING_BUF_SIZE", "\n") + "\n"
source += section(config, "#define MINIMAL_PACKET_SIZE", "#define CODEC_OPUS_APPLICATION")
source += section(tx, "#define MAX_STORAGE_BYTES", "\n") + "\n"
source += r"""

#define LOG_DBG(...) ((void)0)
static int warnings;
static int64_t now_ms;
static int64_t k_uptime_get(void) { return now_ms; }
#define LOG_WRN(...) (++warnings)
#define MIN(a,b) ((a) < (b) ? (a) : (b))
struct ring_buf { size_t used; };
static bool ring_buf_is_empty(struct ring_buf *b) { return !b->used; }
static size_t ring_buf_put(struct ring_buf *b, uint8_t *data, size_t n);
static size_t ring_buf_get(struct ring_buf *b, uint8_t *data, size_t n);
"""
source += section(tx, "#define RING_BUFFER_HEADER_SIZE", "K_THREAD_STACK_DEFINE(pusher_stack")
source += r"""
// Fixed-size records, with the same byte capacity as the device queue.
static size_t ring_buf_put(struct ring_buf *b, uint8_t *data, size_t n) {
    if (b->used + n > sizeof(tx_queue)) return 0;
    memcpy(tx_queue + b->used, data, n);
    b->used += n;
    return n;
}
static size_t ring_buf_get(struct ring_buf *b, uint8_t *data, size_t n) {
    if (b->used < n) return 0;
    memcpy(data, tx_queue, n);
    b->used -= n;
    memmove(tx_queue, tx_queue + n, b->used);
    return n;
}
static unsigned notifications;
static uint16_t last_id;
static uint8_t payload[CODEC_OUTPUT_MAX_BYTES];
struct bt_conn { uint16_t mtu; };
static struct { int attrs[2]; } audio_service;
static uint16_t bt_gatt_get_mtu(struct bt_conn *conn) { return conn->mtu; }
static int bt_gatt_notify(struct bt_conn *conn, int *attr, uint8_t *data, unsigned len) {
    assert(len == sizeof(payload) + NET_BUFFER_HEADER_SIZE && len + 3 <= conn->mtu);
    assert(data[2] == 0);
    last_id = data[0] | data[1] << 8;
    memcpy(payload, data + NET_BUFFER_HEADER_SIZE, sizeof(payload));
    notifications++;
    return 0;
}
static void stage_storage_frame(void) {
    tx_buffer_size = 8;
    memset(tx_buffer + RING_BUFFER_HEADER_SIZE, 0x55, tx_buffer_size);
    tx_frame_pending = true;
}
"""
source += section(sd, "static int audio_path(", "uint32_t get_file_size(")
source += section(sd, "int move_write_pointer(", "int read_audio_data(")
source += section(sd, "int write_to_file(", "static int clear_audio_file_locked(")
source += section(sd, "int save_offset(", "void sd_off(")
source += section(tx, "static uint16_t packet_next_index", "#define OPUS_PREFIX_LENGTH")
source += section(tx, "#define OPUS_PREFIX_LENGTH", "static bool use_storage")
source += section(sd, "static int delete_audio_file_locked(", "int save_offset(")
source += section(tx, "int broadcast_audio_packets(", "void accel_off(")
source += r"""
#define BT_GATT_CCC_NOTIFY 1
static struct bt_conn *bt_conn_ref(struct bt_conn *conn) { return conn; }
static void bt_conn_unref(struct bt_conn *conn) {}
static bool bt_gatt_is_subscribed(struct bt_conn *conn, int *attr, int type) { return true; }
static bool is_sd_on(void) { assert(0 && "connected storage access"); return true; }
static void k_yield(void) {}
static bool storage_is_on = true;
static uint8_t heartbeat_count;
static void drain_subscribed(struct bt_conn *current_connection) {
    // Run the production drain loop once per simulated pusher wake.
"""
source += section(tx, "        while (tx_frame_pending", "\n    }\n}")
source += r"""
}
int main(void) {
    assert(initialize_audio_file(100) < 0 && opens == 0);
    open_rc = -EIO;
    assert(initialize_audio_file(1) == -EIO && closes == 0);
    open_rc = 0;
    close_rc = -EIO;
    assert(initialize_audio_file(1) == -EIO && closes == 1);
    close_rc = 0;
    assert(initialize_audio_file(1) == 0);
    assert(move_write_pointer(1) == 0);
    memset(storage_temp_data, 0x4a, sizeof(storage_temp_data));
    buffer_offset = 435;
    stage_storage_frame();
    open_rc = -ENOENT;
    assert(!write_to_storage() && tx_frame_pending && used == 0 && closes == 2);
    open_rc = 0;
    storage_reset_pending_append();
    assert(buffer_offset == MAX_WRITE_SIZE && storage_temp_data[0] == 0x4a);
    limit = 0;
    assert(!write_to_storage() && tx_frame_pending && used == 0 && closes == 3);
    limit = 17;
    fail_after = 34;
    assert(!write_to_storage() && tx_frame_pending && used == 34 && closes == 4);
    fail_after = -1;
    assert(write_to_storage() && !tx_frame_pending && used == 440 && buffer_offset == 9);
    for (int i = 0; i < 435; i++) assert(file[i] == 0x4a);
    assert(file[435] == 8 && storage_temp_data[0] == 8);
    buffer_offset = 430;
    stage_storage_frame();
    close_rc = -EIO;
    assert(!write_to_storage() && used == 880 && !tx_frame_pending);
    close_rc = 0;
    stage_storage_frame();
    assert(write_to_storage() && used == 880 && buffer_offset == 9);
    // Routine cleanup of a transferred file must preserve RAM-only audio.
    storage_reset_pending_append();
    assert(buffer_offset == 9 && storage_temp_data[1] == 0x55);
    assert(storage_temp_data[9] == 0 && storage_temp_data[439] == 0);
    assert(file[870] == 8 && file[878] == 0x55);
    buffer_offset = 435;
    stage_storage_frame();
    limit = 17;
    fail_after = 897;
    assert(!write_to_storage() && storage_accepted == 17);
    assert(clear_audio_directory() == 0 && !locked && file_count == 1);
    assert(storage_accepted == 0 && buffer_offset == 0);
    assert(write_to_storage() && used == 897 && buffer_offset == 9);
    file_num_array[0] = MAX_STORAGE_BYTES - MAX_WRITE_SIZE;
    buffer_offset = 430;
    stage_storage_frame();
    fail_after = -1;
    assert(write_to_storage() && file_num_array[0] == MAX_STORAGE_BYTES);
    stage_storage_frame();
    assert(!write_to_storage() && tx_frame_pending && buffer_offset == 0);
    int before = closes;
    used = 0;
    limit = 4;
    assert(save_offset(0x87654321U) == 0 && file[0] == 0x21 && file[3] == 0x87);
    assert(get_offset() == 0x87654321U && closes == before + 2);
    read_rc = 3;
    assert(get_offset() == 0 && closes == before + 3);
    read_rc = -EIO;
    assert(get_offset() == 0 && closes == before + 4);
    limit = 2;
    assert(save_offset(99) == -EIO && closes == before + 5);
    read_rc = 4;
    assert(used == 2 && get_offset() == 0);
    before++;
    fail_after = 0;
    assert(save_offset(99) == -ENOSPC && closes == before + 6);
    close_rc = -EIO;
    read_rc = 4;
    assert(get_offset() == 0 && closes == before + 7);
    open_rc = -ENOENT;
    assert(get_offset() == 0 && closes == before + 7);

    open_rc = close_rc = 0;
    used = 4;
    sys_put_le32(441, file);
    audio_size = 440;
    update_file_size();
    assert(file_num_array[0] == 440 && file_num_array[1] == 0);
    sys_put_le32(123, file);
    update_file_size();
    assert(file_num_array[0] == 440 && file_num_array[1] == 123);

    consume_tx_frame(); // Clear the pending storage test frame.
    struct bt_conn conn = {100};
    uint8_t frame[CODEC_OUTPUT_MAX_BYTES];
    for (unsigned i = 0; i < sizeof(frame); ++i) frame[i] = i;
    assert(broadcast_audio_packets(frame, sizeof(frame)) == 0);
    drain_subscribed(&conn);
    assert(notifications == 1 && last_id == 0 && !memcmp(payload, frame, sizeof(frame)));

    conn.mtu = 23;
    const unsigned drops = NETWORK_RING_BUF_SIZE + 8;
    int before_wakes = wakes;
    for (unsigned i = 0; i < drops; ++i) {
        frame[0] = i;
        assert(broadcast_audio_packets(frame, sizeof(frame)) == 0);
        drain_subscribed(&conn);
        assert(ring_buf_is_empty(&ring_buf) && !tx_frame_pending && notifications == 1);
    }
    assert(wakes == before_wakes + drops && low_mtu_drops == drops && warnings == 1);
    assert(!push_to_gatt(&conn) && low_mtu_drops == drops);

    const uint16_t mtus[] = {100, 185, 247, 517};
    for (unsigned i = 0; i < sizeof(mtus)/sizeof(mtus[0]); ++i) {
        conn.mtu = mtus[i];
        frame[0] = 0xf0 + i;
        assert(broadcast_audio_packets(frame, sizeof(frame)) == 0);
        drain_subscribed(&conn);
        assert(notifications == 2 + i && last_id == drops + 1 + i);
        assert(!memcmp(payload, frame, sizeof(frame)));
    }

    // A genuinely full queue must still wake the pusher after failed retries.
    for (unsigned i = 0; i < NETWORK_RING_BUF_SIZE; ++i)
        assert(broadcast_audio_packets(frame, sizeof(frame)) == 0);
    before_wakes = wakes;
    assert(broadcast_audio_packets(frame, sizeof(frame)) == -1 && wakes == before_wakes + 1);
    conn.mtu = 99;
    now_ms = 10000;
    drain_subscribed(&conn);
    assert(ring_buf_is_empty(&ring_buf) && !tx_frame_pending);
    assert(low_mtu_drops == drops + NETWORK_RING_BUF_SIZE && warnings == 2);
    return 0;
}
"""

with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / "test"
    subprocess.run([*shlex.split(os.getenv("CC", "cc")), "-std=c11", "-x", "c", "-", "-o", exe],
                   input=source, text=True, check=True)
    subprocess.run([exe], check=True)
