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

/* The settings subsystem's own lock (subsys/settings/src/settings.c): a load
 * holds it like settings_load_subtree() does, so saves wait for it. */
extern struct k_mutex settings_lock;
#define LOAD_LOCK() k_mutex_lock(&settings_lock, K_FOREVER)
#define LOAD_UNLOCK() k_mutex_unlock(&settings_lock)
#else
#define LOAD_LOCK()
#define LOAD_UNLOCK()
#endif

#define NAME_MAX_LEN (SETTINGS_MAX_NAME_LEN + SETTINGS_EXTRA_LEN + 1)
/* Values are read in full before use; Bluetooth records are under 100 bytes. */
#define VALUE_READ_LEN 256U

typedef bool (*record_filter_t)(const char *name, const char *scope);
typedef int (*record_visit_t)(struct nvs_fs *fs, uint16_t id, const char *name, size_t value_len, void *arg);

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

/* Visits every complete record that `wants` takes, after reading its full
 * value, from the highest id down like the stock loader. Returns 0, the
 * visitor's nonzero value, or a negative errno for the count, for any name (an
 * unreadable name could belong to any scope), or for a wanted value. Free ids
 * and half-written records are skipped and never touched. With !read_values,
 * every named record is visited with value_len 0 and no value is read. */
static int
walk(struct nvs_fs *fs, record_filter_t wants, const char *scope, bool read_values, record_visit_t visit, void *arg)
{
    uint16_t last;
    int err = read_count(fs, &last);
    if (err) {
        return err;
    }
    uint8_t value[VALUE_READ_LEN];
    for (uint16_t id = last; id > NVS_NAMECNT_ID; id--) {
        char name[NAME_MAX_LEN];
        ssize_t name_len = nvs_read(fs, id, name, sizeof(name) - 1);
        if (read_failed(name_len)) {
            err = (int) name_len;
            break;
        }
        if (name_len <= 0) {
            continue; /* a free id, or a value whose name was never written */
        }
        if ((size_t) name_len >= sizeof(name)) {
            err = -EIO; /* longer than any settings name */
            break;
        }
        name[name_len] = '\0';
        if (!wants(name, scope)) {
            continue;
        }
        ssize_t value_len = 0;
        if (read_values) {
            value_len = nvs_read(fs, id + NVS_NAME_ID_OFFSET, value, sizeof(value));
            if (read_failed(value_len)) {
                err = (int) value_len;
                break;
            }
            if (value_len <= 0) {
                continue; /* a name whose value is missing: the next save reuses it */
            }
        }
        err = visit(fs, id, name, (size_t) value_len, arg);
        if (err) {
            break;
        }
    }
    wipe(value, sizeof(value));
    return err;
}

static int walk_records(struct nvs_fs *fs, record_filter_t wants, const char *scope, record_visit_t visit, void *arg)
{
    return walk(fs, wants, scope, true, visit, arg);
}

struct walk_adapter {
    bond_store_visit_t visit;
    void *arg;
};

static int adapt_visit(struct nvs_fs *fs, uint16_t id, const char *name, size_t value_len, void *arg)
{
    ARG_UNUSED(fs);
    ARG_UNUSED(id);
    struct walk_adapter *adapter = arg;
    return adapter->visit(name, value_len, adapter->arg);
}

int bond_store_walk(const char *prefix, bond_store_visit_t visit, void *arg)
{
    struct nvs_fs *fs = store_fs();
    if (fs == NULL) {
        return -ENODEV;
    }
    struct walk_adapter adapter = {.visit = visit, .arg = arg};
    return walk_records(fs, has_prefix, prefix, adapt_visit, &adapter);
}

int bond_store_names(const char *prefix, bond_store_visit_t visit, void *arg)
{
    struct nvs_fs *fs = store_fs();
    if (fs == NULL) {
        return -ENODEV;
    }
    struct walk_adapter adapter = {.visit = visit, .arg = arg};
    return walk(fs, has_prefix, prefix, false, adapt_visit, &adapter);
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
    uint16_t id;
    size_t value_len;
};

static int read_visit(struct nvs_fs *fs, uint16_t id, const char *name, size_t value_len, void *arg)
{
    ARG_UNUSED(fs);
    ARG_UNUSED(name);
    struct named_read *nr = arg;
    /* Keep walking: a load applies the lowest id last, so that copy is the
     * one the host holds, and every other name must still read. */
    nr->id = id;
    nr->value_len = value_len;
    return 0;
}

ssize_t bond_store_read(const char *name, void *buf, size_t len)
{
    struct nvs_fs *fs = store_fs();
    if (fs == NULL) {
        return -ENODEV;
    }
    struct named_read nr = {0};
    int err = walk_records(fs, is_named, name, read_visit, &nr);
    if (err < 0) {
        return err;
    }
    if (nr.id == 0) {
        return -ENOENT;
    }
    if (buf != NULL && len > 0) {
        ssize_t copied = nvs_read(fs, nr.id + NVS_NAME_ID_OFFSET, buf, len);
        if (copied < 0) {
            return copied == -ENOENT ? -EIO : copied; /* it read a moment ago */
        }
    }
    return (ssize_t) nr.value_len;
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

static int verify_visit(struct nvs_fs *fs, uint16_t id, const char *name, size_t value_len, void *arg)
{
    ARG_UNUSED(fs);
    ARG_UNUSED(id);
    ARG_UNUSED(name);
    ARG_UNUSED(value_len);
    ARG_UNUSED(arg);
    return 0;
}

struct dispatch {
    struct nvs_fs *fs;
    const struct settings_load_arg *arg;
    uint16_t id;
    int read_err;
};

static ssize_t dispatch_read(void *cb_arg, void *data, size_t len)
{
    struct dispatch *d = cb_arg;
    ssize_t rc = nvs_read(d->fs, d->id + NVS_NAME_ID_OFFSET, data, len);
    if (rc < 0) {
        if (d->read_err == 0) {
            d->read_err = rc == -ENOENT ? -EIO : (int) rc;
        }
        return rc;
    }
    return rc > (ssize_t) len ? (ssize_t) len : rc;
}

static int dispatch_visit(struct nvs_fs *fs, uint16_t id, const char *name, size_t value_len, void *arg)
{
    ARG_UNUSED(fs);
    struct dispatch *d = arg;
    d->id = id;
    int ret = settings_call_set_handler(name, value_len, dispatch_read, d, d->arg);
    if (d->read_err) {
        return d->read_err;
    }
    return ret != 0 ? 1 : 0; /* a direct-load callback stopped the load */
}

static int load(const char *subtree, settings_load_direct_cb cb, void *param)
{
    struct nvs_fs *fs = store_fs();
    if (fs == NULL) {
        /* No NVS behind settings (SAFE's RAM store): nothing to prune. */
        return cb != NULL ? settings_load_subtree_direct(subtree, cb, param) : settings_load_subtree(subtree);
    }
    LOAD_LOCK();
    int err = check_count(fs);
    if (err == 0) {
        /* Read everything first: no handler runs unless the whole subtree reads. */
        err = walk_records(fs, in_subtree, subtree, verify_visit, NULL);
    }
    if (err == 0) {
        const struct settings_load_arg arg = {.subtree = subtree, .cb = cb, .param = param};
        struct dispatch d = {.fs = fs, .arg = &arg};
        err = walk_records(fs, in_subtree, subtree, dispatch_visit, &d);
        if (err > 0) {
            err = 0;
        }
        if (err == 0 && cb == NULL) {
            err = settings_commit_subtree(subtree);
        }
    } else {
        printk("Settings: \"%s\" not loaded, a record did not read (err %d); nothing pruned\n",
               subtree != NULL ? subtree : "",
               err);
    }
    LOAD_UNLOCK();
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

#endif
