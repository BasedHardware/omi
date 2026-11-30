/* Error-reporting reads of the NVS settings records behind bonds (bond_store.h).
 *
 * Layout of Zephyr 3.7 settings_nvs (subsys/settings/include/settings/
 * settings_nvs.h): the highest name id in use is stored at NVS_NAMECNT_ID;
 * each record keeps its name at an id above it and its value at that id plus
 * NVS_NAME_ID_OFFSET. A save writes the count first, then the value, then the
 * name, so a walk down from the stored count covers every record.
 */
#include "bond_store.h"

#include <errno.h>
#include <string.h>
#include <zephyr/fs/nvs.h>
#include <zephyr/settings/settings.h>
#include <zephyr/sys/printk.h>

#define BOND_STORE_NAMECNT_ID 0x8000U
#define BOND_STORE_NAME_ID_OFFSET 0x4000U
#define BOND_STORE_NAME_MAX (SETTINGS_MAX_NAME_LEN + SETTINGS_EXTRA_LEN + 1)

typedef int (*record_visit_t)(struct nvs_fs *fs, uint16_t id, const char *name, size_t value_len, void *arg);

static struct nvs_fs *bond_store_fs(void)
{
    void *storage = NULL;
    if (settings_storage_get(&storage) != 0) {
        return NULL;
    }
    return storage;
}

static bool read_failed(ssize_t rc)
{
    return rc < 0 && rc != -ENOENT;
}

/* Visits every complete, readable record. Returns 0, the visitor's nonzero
 * value, or a negative errno for the first entry that could not be read. */
static int walk_records(record_visit_t visit, void *arg)
{
    struct nvs_fs *fs = bond_store_fs();
    if (fs == NULL) {
        return -ENODEV;
    }
    uint16_t last = 0;
    ssize_t rc = nvs_read(fs, BOND_STORE_NAMECNT_ID, &last, sizeof(last));
    if (rc == -ENOENT) {
        return 0; /* nothing was ever stored */
    }
    if (rc != (ssize_t) sizeof(last)) {
        return rc < 0 ? (int) rc : -EIO;
    }
    if (last < BOND_STORE_NAMECNT_ID || last >= BOND_STORE_NAMECNT_ID + BOND_STORE_NAME_ID_OFFSET) {
        return -EIO; /* a count no save could have written */
    }
    for (uint16_t id = last; id > BOND_STORE_NAMECNT_ID; id--) {
        char name[BOND_STORE_NAME_MAX];
        uint8_t probe;
        ssize_t name_len = nvs_read(fs, id, name, sizeof(name) - 1);
        ssize_t value_len = nvs_read(fs, id + BOND_STORE_NAME_ID_OFFSET, &probe, sizeof(probe));
        if (read_failed(name_len)) {
            return (int) name_len;
        }
        if (read_failed(value_len)) {
            return (int) value_len;
        }
        if (name_len <= 0 || value_len < 0) {
            continue; /* free id, or half a record the next save reuses */
        }
        if ((size_t) name_len >= sizeof(name)) {
            return -EIO; /* longer than any settings name */
        }
        name[name_len] = '\0';
        int stop = visit(fs, id, name, (size_t) value_len, arg);
        if (stop) {
            return stop;
        }
    }
    return 0;
}

struct walk_adapter {
    bond_store_visit_t visit;
    void *arg;
};

static int adapt_visit(struct nvs_fs *fs, uint16_t id, const char *name, size_t value_len, void *arg)
{
    (void) fs;
    (void) id;
    struct walk_adapter *adapter = arg;
    return adapter->visit(name, value_len, adapter->arg);
}

int bond_store_walk(bond_store_visit_t visit, void *arg)
{
    struct walk_adapter adapter = {.visit = visit, .arg = arg};
    return walk_records(adapt_visit, &adapter);
}

struct prefix_count {
    const char *prefix;
    size_t prefix_len;
    int count;
};

static int count_visit(const char *name, size_t value_len, void *arg)
{
    struct prefix_count *pc = arg;
    if (value_len > 0 && strncmp(name, pc->prefix, pc->prefix_len) == 0) {
        pc->count++;
    }
    return 0;
}

int bond_store_count(const char *prefix)
{
    struct prefix_count pc = {.prefix = prefix, .prefix_len = strlen(prefix)};
    int err = bond_store_walk(count_visit, &pc);
    return err < 0 ? err : pc.count;
}

struct named_read {
    const char *name;
    void *buf;
    size_t len;
    ssize_t result;
};

static int read_visit(struct nvs_fs *fs, uint16_t id, const char *name, size_t value_len, void *arg)
{
    struct named_read *nr = arg;
    if (strcmp(name, nr->name) != 0) {
        return 0;
    }
    nr->result = (ssize_t) value_len;
    if (nr->len > 0) {
        ssize_t copied = nvs_read(fs, id + BOND_STORE_NAME_ID_OFFSET, nr->buf, nr->len);
        if (copied < 0) {
            nr->result = copied;
        }
    }
    return 1;
}

ssize_t bond_store_read(const char *name, void *buf, size_t len)
{
    /* Any unreadable record before the match makes the answer unprovable. */
    struct named_read nr = {.name = name, .buf = buf, .len = len, .result = -ENOENT};
    int err = walk_records(read_visit, &nr);
    return err < 0 ? err : nr.result;
}

void bond_store_key_name(const uint8_t addr[6], uint8_t type, char *out, size_t out_len)
{
    snprintk(out,
             out_len,
             "bt/keys/%02x%02x%02x%02x%02x%02x%u",
             addr[5],
             addr[4],
             addr[3],
             addr[2],
             addr[1],
             addr[0],
             (unsigned int) type);
}
