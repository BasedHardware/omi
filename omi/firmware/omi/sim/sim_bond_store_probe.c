/* Sim-only (CONFIG_OMI_SIM_BOND_STORE_READ_FAULT): a bond record written
 * through the real settings/NVS backend stops reading, then the production
 * boot loads run against it: app_settings_init() (the normal "omi" load) and
 * the Bluetooth subtree load transport_start() and transport_start_safe()
 * use. Neither may prune the record; the Bluetooth load reports the failure,
 * and a record whose name does not read fails every load.
 * scenarios/ble/bond-store-read-fault.yaml checks the log lines below. */
#include <errno.h>
#include <string.h>
#include <zephyr/fs/nvs.h>
#include <zephyr/settings/settings.h>
#include <zephyr/sys/printk.h>

#include "bond_store.h"
#include "lib/core/settings.h"

#define PROBE_KEY "bt/keys/aabbccddeeff0"
#define PROBE_NAMECNT_ID 0x8000U
#define PROBE_NAME_ID_OFFSET 0x4000U
#define PROBE_KEY_LEN 64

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

static void report_preserved(const char *when, const uint8_t *key)
{
    uint8_t readback[PROBE_KEY_LEN] = {0};
    ssize_t len = bond_store_read(PROBE_KEY, readback, sizeof(readback));
    bool same = len == PROBE_KEY_LEN && memcmp(readback, key, PROBE_KEY_LEN) == 0;
    printk("BOND_STORE_PROBE: %s count %d same %d\n", when, bond_store_count("bt/keys/"), same);
}

void sim_bond_store_probe(void)
{
    uint8_t key[PROBE_KEY_LEN];
    for (size_t i = 0; i < sizeof(key); i++) {
        key[i] = (uint8_t) (i + 1U);
    }
    void *storage = NULL;
    int err = settings_save_one(PROBE_KEY, key, sizeof(key));
    (void) settings_storage_get(&storage);
    int id = storage != NULL ? probe_record_id(storage) : -1;
    printk("BOND_STORE_PROBE: saved %d id %d\n", err, id);
    printk("BOND_STORE_PROBE: readable %d\n", bond_store_count("bt/keys/"));
    if (id < 0) {
        return;
    }

    /* The bond's value stops reading before the boot loads. */
    fail_id = id + PROBE_NAME_ID_OFFSET;
    printk("BOND_STORE_PROBE: unreadable %d\n", bond_store_count("bt/keys/"));
    printk("BOND_STORE_PROBE: app settings load rc %d\n", app_settings_init());
    printk("BOND_STORE_PROBE: bt load rc %d\n", bond_store_load_subtree("bt"));
    fail_id = -1;
    report_preserved("after value fault", key);

    /* The bond's name stops reading: it could be any record, so every load fails. */
    fail_id = id;
    printk("BOND_STORE_PROBE: unknown record app settings load rc %d\n", app_settings_init());
    printk("BOND_STORE_PROBE: unknown record bt load rc %d\n", bond_store_load_subtree("bt"));
    fail_id = -1;
    report_preserved("after name fault", key);
    printk("BOND_STORE_PROBE: recovered bt load rc %d\n", bond_store_load_subtree("bt"));
}
