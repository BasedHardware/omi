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
static bool write_to_tx_queue(uint8_t *data, size_t size) { return false; }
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
source += section((ROOT / "config.h").read_text(), "#define MINIMAL_PACKET_SIZE", "#define CODEC_OPUS_APPLICATION")
source += section(tx, "#define MAX_STORAGE_BYTES", "\n") + "\n"
source += r"""

#define RING_BUFFER_HEADER_SIZE 2
#define LOG_DBG(...) ((void)0)
#define MIN(a,b) ((a) < (b) ? (a) : (b))
static uint8_t tx_buffer[CODEC_OUTPUT_MAX_BYTES + 2];
static unsigned received, fragments;
struct bt_conn { uint16_t mtu; };
static struct { int attrs[2]; } audio_service;
static uint16_t bt_gatt_get_mtu(struct bt_conn *conn) { return conn->mtu; }
static int bt_gatt_notify(struct bt_conn *conn, int *attr, uint8_t *data, unsigned len) {
    assert(len > 3 && len + 3 <= conn->mtu);
    assert(data[2] == fragments++);
    assert(!memcmp(data + 3, tx_buffer + 2 + received, len - 3));
    received += len - 3;
    return 0;
}
static unsigned tx_buffer_size = 8;
static bool pending;
static bool load_tx_frame(void) { return pending; }
static void consume_tx_frame(void) { pending = false; }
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
    memset(tx_buffer + 2, 0x55, tx_buffer_size);
    buffer_offset = 435;
    pending = true;
    open_rc = -ENOENT;
    assert(!write_to_storage() && pending && used == 0 && closes == 2);
    open_rc = 0;
    storage_reset_pending_append();
    assert(buffer_offset == MAX_WRITE_SIZE && storage_temp_data[0] == 0x4a);
    limit = 0;
    assert(!write_to_storage() && pending && used == 0 && closes == 3);
    limit = 17;
    fail_after = 34;
    assert(!write_to_storage() && pending && used == 34 && closes == 4);
    fail_after = -1;
    assert(write_to_storage() && !pending && used == 440 && buffer_offset == 9);
    for (int i = 0; i < 435; i++) assert(file[i] == 0x4a);
    assert(file[435] == 8 && storage_temp_data[0] == 8);
    buffer_offset = 430;
    pending = true;
    close_rc = -EIO;
    assert(!write_to_storage() && used == 880 && !pending);
    close_rc = 0;
    pending = true;
    assert(write_to_storage() && used == 880 && buffer_offset == 9);
    // Routine cleanup of a transferred file must preserve RAM-only audio.
    storage_reset_pending_append();
    assert(buffer_offset == 9 && storage_temp_data[1] == 0x55);
    assert(storage_temp_data[9] == 0 && storage_temp_data[439] == 0);
    assert(file[870] == 8 && file[878] == 0x55);
    buffer_offset = 435;
    pending = true;
    limit = 17;
    fail_after = 897;
    assert(!write_to_storage() && storage_accepted == 17);
    assert(clear_audio_directory() == 0 && !locked && file_count == 1);
    assert(storage_accepted == 0 && buffer_offset == 0);
    assert(write_to_storage() && used == 897 && buffer_offset == 9);
    file_num_array[0] = MAX_STORAGE_BYTES - MAX_WRITE_SIZE;
    buffer_offset = 430;
    pending = true;
    fail_after = -1;
    assert(write_to_storage() && file_num_array[0] == MAX_STORAGE_BYTES);
    pending = true;
    assert(!write_to_storage() && pending && buffer_offset == 0);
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

    const uint16_t mtus[] = {23, 100, 185, 247, 517};
    tx_buffer_size = CODEC_OUTPUT_MAX_BYTES;
    for (unsigned i = 0; i < tx_buffer_size; ++i) tx_buffer[i+2] = i;
    for (unsigned i = 0; i < sizeof(mtus)/sizeof(mtus[0]); ++i) {
        struct bt_conn conn = {mtus[i]};
        received = fragments = 0;
        pending = true;
        if (conn.mtu < MINIMAL_PACKET_SIZE) {
            assert(!push_to_gatt(&conn) && pending && !received && !fragments);
            conn.mtu = MINIMAL_PACKET_SIZE;
        }
        assert(push_to_gatt(&conn) && !pending && received == tx_buffer_size);
        assert(fragments == 1);
    }
    assert(broadcast_audio_packets(tx_buffer, 8) == -1 && wakes == 1);
    return 0;
}
"""

with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / "test"
    subprocess.run([*shlex.split(os.getenv("CC", "cc")), "-std=c11", "-x", "c", "-", "-o", exe],
                   input=source, text=True, check=True)
    subprocess.run([exe], check=True)
