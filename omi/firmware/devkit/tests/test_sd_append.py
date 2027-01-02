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
static uint8_t tx_buffer[100];
static unsigned tx_buffer_size = 8;
static bool pending;
static bool load_tx_frame(void) { return pending; }
static void consume_tx_frame(void) { pending = false; }
"""
source += section(sd, "static int audio_path(", "uint32_t get_file_size(")
source += section(sd, "int move_write_pointer(", "int read_audio_data(")
source += section(sd, "int write_to_file(", "int get_file_contents(")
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
    assert(broadcast_audio_packets(tx_buffer, 8) == -1 && wakes == 1);
    return 0;
}
"""

with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / "test"
    subprocess.run([*shlex.split(os.getenv("CC", "cc")), "-std=c11", "-x", "c", "-", "-o", exe],
                   input=source, text=True, check=True)
    subprocess.run([exe], check=True)
