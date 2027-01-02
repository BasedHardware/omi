"""Run the DevKit storage worker against a fake SD card and connected GATT peer."""

import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest


class StorageTxTest(unittest.TestCase):
    def test_worker(self):
        source = (Path(__file__).resolve().parents[1] / "src/storage.c").read_text()
        commands = source[source.index("#define READ_COMMAND"):source.index("static void storage_config_changed_handler")]
        worker = source[source.index("uint8_t transport_started"):source.index("int storage_init(")]
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "storage_tx"
            subprocess.run(
                shlex.split(os.environ.get("CC", "cc")) + ["-std=c11", "-x", "c", "-", "-o", str(binary)],
                input=STUBS + commands + worker + EXERCISE,
                text=True,
                check=True,
            )
            for case in ("exhausted", "permanent", "transient", "short", "stop", "disconnect", "replace"):
                with self.subTest(case=case):
                    subprocess.run([binary, case], check=True, timeout=5, cwd=directory)


STUBS = r"""
#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <errno.h>
#include <setjmp.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#define MIN(a, b) ((a) < (b) ? (a) : (b))
#define LOG_PRINTK(...)
#define LOG_INF(...)
#define LOG_ERR(...)
#define K_MSEC(ms) (ms)
#define k_sleep(ms) k_msleep(ms)

struct bt_conn { int unused; };
struct bt_gatt_attr { int unused; };
static struct { struct bt_gatt_attr attrs[2]; } storage_service;
static struct bt_conn peer;
static struct bt_conn *connected = &peer;
static int refs;
static struct bt_conn *bt_conn_ref(struct bt_conn *conn) { refs++; return conn; }
static void bt_conn_unref(struct bt_conn *conn) { refs--; }
static uint8_t file_count = 1;
static uint32_t file_num_array[1];
static struct bt_conn *get_current_connection(void) { return connected; }
static int move_read_pointer(int file) { assert(file == 1); return 0; }
static int get_file_size(int file) { return file_num_array[file - 1]; }
static int clear_audio_file(int file) { abort(); }
static void clear_audio_directory(void) { abort(); }
static int save_offset(uint32_t pos);
static int read_audio_data(uint8_t *buf, int amount, int start);
static int bt_gatt_notify(struct bt_conn *conn, const struct bt_gatt_attr *attr, const void *data, int length);
static void k_msleep(int ms);
static void k_yield(void);
"""

EXERCISE = r"""
static jmp_buf done;
static int ticks, attempts, reads, delays, completions, saves, failure;
static uint32_t accepted, saved;
static const char *scenario;

static int save_offset(uint32_t pos) {
    assert(pos == accepted);
    saved = pos;
    saves++;
    return 0;
}

static int read_audio_data(uint8_t *buf, int amount, int start) {
    assert(start == accepted);
    reads++;
    for (int i = 0; i < amount; i++) buf[i] = (start + i) % 251;
    if (start && failure && !strcmp(scenario, "short")) return amount - 1;
    return amount;
}

static int bt_gatt_notify(struct bt_conn *conn, const struct bt_gatt_attr *attr, const void *data, int length) {
    assert(conn == &peer && connected == conn && refs == 1);
    const uint8_t *bytes = data;
    if (length == 1) {
        assert(bytes[0] == 100 && accepted == file_num_array[0]);
        completions++;
        return 0;
    }
    assert(++attempts <= 10);
    assert(length == MIN(SD_BLE_SIZE, file_num_array[0] - accepted));
    for (int i = 0; i < length; i++) assert(bytes[i] == (accepted + i) % 251);
    if (failure && accepted) {
        if (!strcmp(scenario, "transient")) {
            if (attempts == 2 || attempts == 5) return -EAGAIN;
            if (attempts == 3 || attempts == 6) return -EBUSY;
        } else {
            return !strcmp(scenario, "permanent") ? -EINVAL : -ENOMEM;
        }
    }
    accepted += length;
    return 0;
}

static void k_msleep(int ms) {
    if (ms == 1000 || completions) return;  // Setup or completion delay.
    assert(refs == 1);
    int step = !strcmp(scenario, "transient") ? delays % 2 : delays;
    assert(step < 3 && ms == (10 << step));
    delays++;
    if (!strcmp(scenario, "stop")) {
        uint8_t stop[] = {STOP_COMMAND, 1};
        assert(parse_storage_command(stop, sizeof(stop)) == 0);
    }
    if (!strcmp(scenario, "disconnect")) connected = NULL;
    if (!strcmp(scenario, "replace")) {
        uint8_t read[] = {READ_COMMAND, 1};
        accepted = 0;
        failure = 0;
        assert(parse_storage_command(read, sizeof(read)) == 0);
    }
}

// Let the real worker keep running after it should have stopped.
static void k_yield(void) {
    if (++ticks == 16) longjmp(done, 1);
}

static void run_transfer(uint32_t pos) {
    uint8_t read[] = {READ_COMMAND, 1, pos >> 24, pos >> 16, pos >> 8, pos};
    assert(parse_storage_command(read, sizeof(read)) == 0);
    ticks = 0;
    if (!setjmp(done)) storage_write();
    assert(refs == 0 && remaining_length == 0 && offset == accepted);
}

int main(int argc, char **argv) {
    scenario = argv[1];
    file_num_array[0] = 2 * SD_BLE_SIZE + 17;
    failure = 1;
    run_transfer(0);
    if (!strcmp(scenario, "transient")) {
        assert(attempts == 7 && delays == 4 && reads == 3);
    } else if (!strcmp(scenario, "replace")) {
        assert(attempts == 5 && delays == 1 && saves == 0);
    } else {
        assert(accepted == SD_BLE_SIZE && saved == accepted && saves == 1);
        assert(!completions && reads == 2);
        if (!strcmp(scenario, "exhausted")) assert(attempts == 5 && delays == 3);
        if (!strcmp(scenario, "permanent")) assert(attempts == 2 && delays == 0);
        if (!strcmp(scenario, "short")) assert(attempts == 1 && delays == 0);
        if (!strcmp(scenario, "stop") || !strcmp(scenario, "disconnect")) assert(attempts == 2 && delays == 1);
        connected = &peer;
        failure = 0;
        run_transfer(saved);
    }
    assert(completions == 1 && accepted == file_num_array[0]);
}
"""

if __name__ == "__main__":
    unittest.main()
