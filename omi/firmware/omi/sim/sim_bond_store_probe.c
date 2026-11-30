/* Sim-only (CONFIG_OMI_SIM_BOND_STORE_READ_FAULT): a bond record written
 * through the real settings/NVS backend becomes unreadable after the mount
 * succeeded. The error-reporting bond store (src/bond_store.c) reports the
 * failure; the stock settings loader reports no record at all, and drops it.
 * scenarios/ble/bond-store-read-fault.yaml checks the log lines below. */
#include <errno.h>
#include <string.h>
#include <zephyr/fs/nvs.h>
#include <zephyr/settings/settings.h>
#include <zephyr/sys/printk.h>

#include "bond_store.h"

#define PROBE_KEY "bt/keys/aabbccddeeff0"
#define PROBE_NAMECNT_ID 0x8000U
#define PROBE_NAME_ID_OFFSET 0x4000U

static int fail_id = -1;

ssize_t __real_nvs_read(struct nvs_fs *fs, uint16_t id, void *data, size_t len);

ssize_t __wrap_nvs_read(struct nvs_fs *fs, uint16_t id, void *data, size_t len)
{
    if (fail_id >= 0 && id == (uint16_t) fail_id) {
        return -EIO;
    }
    return __real_nvs_read(fs, id, data, len);
}

/* The probe record's name id, read through the real NVS. */
static int probe_record_id(struct nvs_fs *fs)
{
    uint16_t last = 0;
    if (__real_nvs_read(fs, PROBE_NAMECNT_ID, &last, sizeof(last)) != (ssize_t) sizeof(last)) {
        return -1;
    }
    for (uint16_t id = last; id > PROBE_NAMECNT_ID; id--) {
        char name[sizeof(PROBE_KEY)];
        ssize_t n = __real_nvs_read(fs, id, name, sizeof(name) - 1);
        if (n == (ssize_t) (sizeof(PROBE_KEY) - 1)) {
            name[n] = '\0';
            if (strcmp(name, PROBE_KEY) == 0) {
                return id;
            }
        }
    }
    return -1;
}

static int count_loaded(const char *key, size_t len, settings_read_cb read_cb, void *cb_arg, void *param)
{
    (void) key;
    (void) len;
    (void) read_cb;
    (void) cb_arg;
    ++*(int *) param;
    return 0;
}

void sim_bond_store_probe(void)
{
    static const uint8_t key[16] = {1, 2, 3, 4};
    void *storage = NULL;
    int err = settings_save_one(PROBE_KEY, key, sizeof(key));
    (void) settings_storage_get(&storage);
    int id = storage != NULL ? probe_record_id(storage) : -1;
    printk("BOND_STORE_PROBE: saved %d id %d\n", err, id);
    printk("BOND_STORE_PROBE: readable %d\n", bond_store_count("bt/keys/"));
    if (id < 0) {
        return;
    }
    fail_id = id + PROBE_NAME_ID_OFFSET; /* the record's value no longer reads */
    printk("BOND_STORE_PROBE: unreadable %d\n", bond_store_count("bt/keys/"));
    int seen = 0;
    int rc = settings_load_subtree_direct("bt/keys", count_loaded, &seen);
    printk("BOND_STORE_PROBE: stock loader rc %d saw %d\n", rc, seen);
    fail_id = -1;
    printk("BOND_STORE_PROBE: after stock loader %d\n", bond_store_count("bt/keys/"));
}
