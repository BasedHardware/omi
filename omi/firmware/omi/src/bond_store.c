/* Error-reporting reads and non-destructive loads of the NVS settings records
 * behind bonds (bond_store.h).
 *
 * Layout of Zephyr 3.7 settings_nvs (subsys/settings/include/settings/
 * settings_nvs.h): the highest name id in use is stored at NVS_NAMECNT_ID;
 * each record keeps its name at an id above it and its value at that id plus
 * NVS_NAME_ID_OFFSET. A save writes the count first, then the value, then the
 * name, so a walk down from the stored count covers every record. A save of a
 * new name takes a free id at or below the backend's RAM copy of the count, or
 * the id above it: the backend must never run with a count lower than the
 * stored one.
 *
 * Every walk runs under the settings subsystem's own lock, like the stock
 * loader, so no save lands between a record's checks and its use. Each record
 * is read once: what a caller gets is the bytes the walk read.
 */
#include "bond_store.h"

#include <errno.h>
#include <settings/settings_nvs.h>
#include <string.h>
#include <zephyr/fs/nvs.h>
#include <zephyr/settings/settings.h>
#include <zephyr/sys/printk.h>
#include <zephyr/sys/util.h>
#ifdef __ZEPHYR__
#include <zephyr/kernel.h>

/* The settings subsystem's lock (subsys/settings/src/settings.c). */
extern struct k_mutex settings_lock;
#define STORE_LOCK() k_mutex_lock(&settings_lock, K_FOREVER)
#define STORE_UNLOCK() k_mutex_unlock(&settings_lock)
#else
#define STORE_LOCK()
#define STORE_UNLOCK()
#endif

#define NAME_MAX_LEN (SETTINGS_MAX_NAME_LEN + SETTINGS_EXTRA_LEN + 1)
/* A record value larger than this fails the walk; Bluetooth and application
 * records are under 100 bytes. */
#define VALUE_READ_LEN 512U

typedef bool (*record_filter_t)(const char *name, const char *scope);
/* value holds value_len bytes, as read by the walk (NULL when not read). */
typedef int (*record_visit_t)(const char *name, const uint8_t *value, size_t value_len, void *arg);

static struct nvs_fs *store_fs(void)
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

static void wipe(void *buf, size_t len)
{
    volatile uint8_t *p = buf;
    while (len--) {
        *p++ = 0U;
    }
}

/* The stored record count; NVS_NAMECNT_ID when nothing was ever stored. */
static int read_count(struct nvs_fs *fs, uint16_t *last)
{
    uint16_t value = 0;
    ssize_t rc = nvs_read(fs, NVS_NAMECNT_ID, &value, sizeof(value));
    if (rc == -ENOENT) {
        *last = NVS_NAMECNT_ID;
        return 0;
    }
    if (rc != (ssize_t) sizeof(value)) {
        return rc < 0 ? (int) rc : -EIO;
    }
    if (value < NVS_NAMECNT_ID || value >= NVS_NAMECNT_ID + NVS_NAME_ID_OFFSET) {
        return -EIO; /* a count no save could have written */
    }
    *last = value;
    return 0;
}

static bool has_prefix(const char *name, const char *prefix)
{
    return strncmp(name, prefix, strlen(prefix)) == 0;
}

static bool is_named(const char *name, const char *target)
{
    return strcmp(name, target) == 0;
}

static bool in_subtree(const char *name, const char *subtree)
{
    return subtree == NULL || settings_name_steq(name, subtree, NULL);
}

/* Visits every complete record that `wants` takes, from the highest id down
 * like the stock loader, with its value read once into `value` (capacity
 * bytes). Returns 0, the visitor's nonzero value, or a negative errno for the
 * count, for any name (an unreadable name could belong to any scope), or for a
 * wanted value that does not read or does not fit. Free ids and half-written
 * records are skipped and never touched. With capacity 0 no value is read and
 * every named record is visited with value_len 0. */
static int walk(struct nvs_fs *fs,
                record_filter_t wants,
                const char *scope,
                uint8_t *value,
                size_t capacity,
                record_visit_t visit,
                void *arg)
{
    uint16_t last;
    int err = read_count(fs, &last);
    if (err) {
        return err;
    }
    for (uint16_t id = last; id > NVS_NAMECNT_ID; id--) {
        char name[NAME_MAX_LEN];
        ssize_t name_len = nvs_read(fs, id, name, sizeof(name) - 1);
        if (read_failed(name_len)) {
            return (int) name_len;
        }
        if (name_len <= 0) {
            continue; /* a free id, or a value whose name was never written */
        }
        if ((size_t) name_len >= sizeof(name)) {
            return -EIO; /* longer than any settings name */
        }
        name[name_len] = '\0';
        if (!wants(name, scope)) {
            continue;
        }
        ssize_t value_len = 0;
        if (capacity > 0) {
            value_len = nvs_read(fs, id + NVS_NAME_ID_OFFSET, value, capacity);
            if (read_failed(value_len)) {
                return (int) value_len;
            }
            if (value_len <= 0) {
                continue; /* a name whose value is missing: the next save reuses it */
            }
            if ((size_t) value_len > capacity) {
                return -EMSGSIZE; /* only part of it was read */
            }
        }
        err = visit(name, capacity > 0 ? value : NULL, (size_t) value_len, arg);
        if (err) {
            return err;
        }
    }
    return 0;
}

struct walk_adapter {
    bond_store_visit_t visit;
    void *arg;
};

static int adapt_visit(const char *name, const uint8_t *value, size_t value_len, void *arg)
{
    ARG_UNUSED(value);
    struct walk_adapter *adapter = arg;
    return adapter->visit(name, value_len, adapter->arg);
}

static int locked_walk(const char *prefix, bool read_values, bond_store_visit_t visit, void *arg)
{
    struct nvs_fs *fs = store_fs();
    if (fs == NULL) {
        return -ENODEV;
    }
    uint8_t value[VALUE_READ_LEN];
    struct walk_adapter adapter = {.visit = visit, .arg = arg};
    STORE_LOCK();
    int err = walk(fs, has_prefix, prefix, value, read_values ? sizeof(value) : 0, adapt_visit, &adapter);
    STORE_UNLOCK();
    wipe(value, sizeof(value));
    return err;
}

int bond_store_walk(const char *prefix, bond_store_visit_t visit, void *arg)
{
    return locked_walk(prefix, true, visit, arg);
}

int bond_store_names(const char *prefix, bond_store_visit_t visit, void *arg)
{
    return locked_walk(prefix, false, visit, arg);
}

static int count_visit(const char *name, size_t value_len, void *arg)
{
    ARG_UNUSED(name);
    ARG_UNUSED(value_len);
    (*(int *) arg)++;
    return 0;
}

int bond_store_count(const char *prefix)
{
    int count = 0;
    int err = bond_store_walk(prefix, count_visit, &count);
    return err < 0 ? err : count;
}

struct named_read {
    uint8_t *buf;
    size_t len;
    bool found;
    size_t value_len;
};

static int read_visit(const char *name, const uint8_t *value, size_t value_len, void *arg)
{
    ARG_UNUSED(name);
    struct named_read *nr = arg;
    /* Keep walking: a load applies the lowest id last, so that copy is the
     * one the host holds, and every other name must still read. The bytes
     * are the ones this walk read. */
    nr->found = true;
    nr->value_len = value_len;
    if (nr->buf != NULL && nr->len > 0) {
        memcpy(nr->buf, value, MIN(nr->len, value_len));
    }
    return 0;
}

ssize_t bond_store_read(const char *name, void *buf, size_t len)
{
    struct nvs_fs *fs = store_fs();
    if (fs == NULL) {
        return -ENODEV;
    }
    uint8_t value[VALUE_READ_LEN];
    struct named_read nr = {.buf = buf, .len = len};
    STORE_LOCK();
    int err = walk(fs, is_named, name, value, sizeof(value), read_visit, &nr);
    STORE_UNLOCK();
    wipe(value, sizeof(value));
    if (err < 0) {
        return err;
    }
    return nr.found ? (ssize_t) nr.value_len : -ENOENT;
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

#if defined(CONFIG_BT_SETTINGS) || defined(CONFIG_OMI_SIM_BOND_STORE_READ_FAULT) || defined(BOND_STORE_HOST_TEST)

static struct nvs_fs *frozen_fs;

static int frozen_save(struct settings_store *cs, const char *name, const char *value, size_t val_len)
{
    ARG_UNUSED(cs);
    ARG_UNUSED(name);
    ARG_UNUSED(value);
    ARG_UNUSED(val_len);
    return -EROFS;
}

static void *frozen_storage(struct settings_store *cs)
{
    ARG_UNUSED(cs);
    return frozen_fs; /* reads still go to the partition */
}

static const struct settings_store_itf frozen_itf = {
    .csi_save = frozen_save,
    .csi_storage_get = frozen_storage,
};

static struct settings_store frozen_store = {
    .cs_itf = &frozen_itf,
};

/* The stored count must read, and match the count the backend allocates new
 * ids from (it reads it once at mount, and takes a failed read for an empty
 * store). Otherwise saves are refused for the rest of the boot. */
static int check_count(struct nvs_fs *fs)
{
    uint16_t last;
    int err = read_count(fs, &last);
    if (err == 0 && CONTAINER_OF(fs, struct settings_nvs, cf_nvs)->last_name_id != last) {
        err = -EIO;
    }
    if (err) {
        frozen_fs = fs;
        settings_dst_register(&frozen_store);
        printk("Settings: record count unproven (err %d); writes refused until reboot\n", err);
    }
    return err;
}

/* One load's records, staged from a single read of each: names and exact
 * payloads. Handlers only ever see these bytes. */
#define STAGE_RECORDS 64
#define STAGE_BYTES 4096

struct staged_record {
    uint16_t name_off;
    uint16_t value_off;
    uint16_t value_len;
};

static uint8_t stage_bytes[STAGE_BYTES];
static struct staged_record staged[STAGE_RECORDS];
static size_t staged_count;
static size_t stage_used;
static int rejected_critical;

static int stage_visit(const char *name, const uint8_t *value, size_t value_len, void *arg)
{
    ARG_UNUSED(arg);
    size_t name_size = strlen(name) + 1;
    if (staged_count == STAGE_RECORDS || stage_used + name_size + value_len > sizeof(stage_bytes)) {
        return -ENOMEM;
    }
    struct staged_record *rec = &staged[staged_count++];
    rec->name_off = (uint16_t) stage_used;
    memcpy(&stage_bytes[stage_used], name, name_size);
    stage_used += name_size;
    rec->value_off = (uint16_t) stage_used;
    rec->value_len = (uint16_t) value_len;
    memcpy(&stage_bytes[stage_used], value, value_len);
    stage_used += value_len;
    return 0;
}

struct staged_value {
    const uint8_t *bytes;
    size_t len;
};

static ssize_t staged_read(void *cb_arg, void *data, size_t len)
{
    const struct staged_value *v = cb_arg;
    size_t n = MIN(len, v->len);
    memcpy(data, v->bytes, n);
    return (ssize_t) n;
}

/* Records the Bluetooth host cannot run without the same as before: a
 * rejected one keeps SAFE's settings guard armed (bond_store_rejected()). */
static bool critical_bt_record(const char *name)
{
    return has_prefix(name, "bt/keys/") || is_named(name, "bt/id") || is_named(name, "bt/irk");
}

/* Hands the staged records to the subtree's handlers, or to cb for a direct
 * load, in walk order. A direct callback's negative result ends the load with
 * that error; a positive one ends it without error. A handler's rejection is
 * logged, as the stock loader does, and counted for critical records. */
static int dispatch_staged(const char *subtree, settings_load_direct_cb cb, void *param)
{
    for (size_t i = 0; i < staged_count; i++) {
        const char *name = (const char *) &stage_bytes[staged[i].name_off];
        struct staged_value v = {.bytes = &stage_bytes[staged[i].value_off], .len = staged[i].value_len};
        if (cb != NULL) {
            const char *key = name;
            if (subtree != NULL) {
                (void) settings_name_steq(name, subtree, &key);
            }
            int rc = cb(key, v.len, staged_read, &v, param);
            if (rc != 0) {
                return rc < 0 ? rc : 0;
            }
            continue;
        }
        const char *key = NULL;
        struct settings_handler_static *handler = settings_parse_and_lookup(name, &key);
        if (handler == NULL || handler->h_set == NULL) {
            continue;
        }
        int rc = handler->h_set(key, v.len, staged_read, &v);
        if (rc != 0) {
            printk("Settings: %s rejected by its handler (err %d)\n", name, rc);
            if (critical_bt_record(name)) {
                rejected_critical++;
            }
        }
    }
    return 0;
}

static int load(const char *subtree, settings_load_direct_cb cb, void *param)
{
    struct nvs_fs *fs = store_fs();
    if (fs == NULL) {
        /* No NVS behind settings (SAFE's RAM store): nothing to prune. */
        return cb != NULL ? settings_load_subtree_direct(subtree, cb, param) : settings_load_subtree(subtree);
    }
    uint8_t value[VALUE_READ_LEN];
    STORE_LOCK();
    staged_count = 0;
    stage_used = 0;
    rejected_critical = 0;
    int err = check_count(fs);
    if (err == 0) {
        /* One read of every record: no handler runs unless the whole subtree
         * read, and handlers get exactly those bytes. */
        err = walk(fs, in_subtree, subtree, value, sizeof(value), stage_visit, NULL);
    }
    if (err == 0) {
        err = dispatch_staged(subtree, cb, param);
        if (err == 0 && cb == NULL) {
            err = settings_commit_subtree(subtree);
        }
    } else {
        printk("Settings: \"%s\" not loaded, a record did not read (err %d); nothing pruned\n",
               subtree != NULL ? subtree : "",
               err);
    }
    wipe(stage_bytes, stage_used);
    staged_count = 0;
    stage_used = 0;
    STORE_UNLOCK();
    wipe(value, sizeof(value));
    return err;
}

int bond_store_load_subtree(const char *subtree)
{
    return load(subtree, NULL, NULL);
}

int bond_store_load_subtree_direct(const char *subtree, settings_load_direct_cb cb, void *param)
{
    return load(subtree, cb, param);
}

int bond_store_rejected(void)
{
    return rejected_critical;
}

#endif
