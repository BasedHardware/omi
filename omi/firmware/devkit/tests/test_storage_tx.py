"""Exercise the DevKit's production packet sender with a fake card and GATT peer."""

import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest


class StorageTxTest(unittest.TestCase):
    def test_retry_and_partial_tail(self):
        source = (Path(__file__).resolve().parents[1] / "src/storage.c").read_text()
        start = source.index("\nstatic void write_to_gatt(struct bt_conn *conn)\n")
        sender = source[start:source.index("\nvoid storage_write(void)", start)]
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "storage_tx"
            subprocess.run(
                shlex.split(os.environ.get("CC", "cc")) + ["-std=c11", "-x", "c", "-", "-o", str(binary)],
                input=STUBS + sender + EXERCISE,
                text=True,
                check=True,
            )
            subprocess.run([binary], check=True)


STUBS = r"""
#include <assert.h>
#include <stdint.h>
#define SD_BLE_SIZE 440
#define MIN(a, b) ((a) < (b) ? (a) : (b))
#define LOG_PRINTK(...)
#define LOG_ERR(...)
static int stop_started;
struct bt_conn { int unused; };
static struct { int attrs[2]; } storage_service;
static uint8_t storage_write_buffer[SD_BLE_SIZE];
static uint32_t offset, remaining_length = SD_BLE_SIZE + 17;
static int calls, reads;
static int read_audio_data(uint8_t *buf, int amount, int start) {
    for (int i = 0; i < amount; i++) buf[i] = (start + i) % 251;
    return reads++ == 0 ? amount - 1 : amount;
}
static int bt_gatt_notify(struct bt_conn *conn, int *attr, const void *data, int length) {
    const uint8_t *bytes = data;
    int start = calls < 2 ? 0 : SD_BLE_SIZE;
    assert(length == (calls < 2 ? SD_BLE_SIZE : 17));
    for (int i = 0; i < length; i++) assert(bytes[i] == (start + i) % 251);
    return calls++ == 0 ? -1 : 0;
}
"""

EXERCISE = r"""
int main(void) {
    struct bt_conn conn = {0};
    write_to_gatt(&conn);
    assert(stop_started && calls == 0 && offset == 0 && remaining_length == SD_BLE_SIZE + 17);
    stop_started = 0;
    write_to_gatt(&conn);
    assert(offset == 0 && remaining_length == SD_BLE_SIZE + 17);
    write_to_gatt(&conn);
    assert(offset == SD_BLE_SIZE && remaining_length == 17);
    write_to_gatt(&conn);
    assert(offset == SD_BLE_SIZE + 17 && remaining_length == 0 && calls == 3);
}
"""

if __name__ == "__main__":
    unittest.main()
