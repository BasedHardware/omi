/* Host test for src/bond_store.c: error-reporting reads and non-destructive
 * loads of the settings_nvs layout. The fake NVS stores entries by id exactly
 * as Zephyr 3.7 settings_nvs does (count at 0x8000, name at id, value at
 * id + 0x4000) and fails chosen ids, so an unreadable record must surface as
 * an error, never as an absent bond, and a load must never remove anything. */
#include <errno.h>
#include <settings/settings_nvs.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <zephyr/fs/nvs.h>
#include <zephyr/settings/settings.h>

#include "../src/bond_store.h"

static int failures;
#define CHECK(cond)                                                                                                    \
    do {                                                                                                               \
        if (!(cond)) {                                                                                                 \
            printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);                                                     \
            failures++;                                                                                                \
        }                                                                                                              \
    } while (0)

#define NAMECNT 0x8000U
#define OFFSET 0x4000U
#define SLOTS 256

struct entry {
    bool used;
    uint16_t id;
    uint8_t data[96];
    size_t len;
    int fail;       /* nonzero: nvs_read returns this errno for the id */
    int fail_after; /* the read that starts failing (0: from the first) */
    int reads;
};
static struct entry entries[SLOTS];
static struct settings_nvs backend; /* the NVS backend; its last_name_id is the RAM count */
static bool storage_present = true;
static struct settings_store *dst;

/* Settings core doubles: what the loader calls instead of the stock NVS load. */
static int stock_loads, commits, handler_calls, direct_calls;
static char last_commit[32];
static char handled[8][32];
static uint8_t handled_value[8][96];
static ssize_t handled_len[8];
static int stop_direct_after;
static int direct_result;       /* what direct_cb returns once it stops the load */
static const char *reject_name; /* the handler rejects this record */

static struct entry *slot(uint16_t id, bool create)
{
    for (int i = 0; i < SLOTS; i++) {
        if (entries[i].used && entries[i].id == id) {
            return &entries[i];
        }
    }
    for (int i = 0; create && i < SLOTS; i++) {
        if (!entries[i].used) {
            entries[i] = (struct entry){.used = true, .id = id};
            return &entries[i];
        }
    }
    return NULL;
}

static void put(uint16_t id, const void *data, size_t len)
{
    struct entry *e = slot(id, true);
    memcpy(e->data, data, len);
    e->len = len;
    e->fail = 0;
    e->fail_after = 0;
    e->reads = 0;
}

static void fail(uint16_t id, int err)
{
    struct entry *e = slot(id, true);
    e->fail = err;
    e->fail_after = 0;
    e->reads = 0;
}

static void erase(uint16_t id)
{
    struct entry *e = slot(id, false);
    if (e != NULL) {
        e->used = false;
    }
}

static uint16_t stored_count(void)
{
    uint16_t last = NAMECNT;
    struct entry *count = slot(NAMECNT, false);
    if (count != NULL) {
        memcpy(&last, count->data, sizeof(last));
    }
    return last;
}

/* A settings record as settings_nvs_save() lays it out; the backend's RAM
 * count follows the stored one, as after a clean mount. */
static void record(uint16_t id, const char *name, const void *value, size_t len)
{
    uint16_t last = stored_count();
    if (id > last) {
        last = id;
        put(NAMECNT, &last, sizeof(last));
    }
    put(id + OFFSET, value, len);
    put(id, name, strlen(name));
    backend.last_name_id = last;
}

ssize_t nvs_read(struct nvs_fs *f, uint16_t id, void *data, size_t len)
{
    CHECK(f == &backend.cf_nvs);
    struct entry *e = slot(id, false);
    if (e == NULL) {
        return -ENOENT;
    }
    if (e->fail && e->reads++ >= e->fail_after) {
        return -e->fail;
    }
    memcpy(data, e->data, len < e->len ? len : e->len);
    return (ssize_t) e->len;
}

int settings_storage_get(void **storage)
{
    if (!storage_present) {
        return -ENOENT;
    }
    *storage =
        dst != NULL && dst->cs_itf->csi_storage_get != NULL ? dst->cs_itf->csi_storage_get(dst) : &backend.cf_nvs;
    return 0;
}

void settings_dst_register(struct settings_store *cs)
{
    dst = cs;
}

int settings_save_one(const char *name, const void *value, size_t val_len)
{
    if (dst != NULL) {
        return dst->cs_itf->csi_save(dst, name, value, val_len);
    }
    record((uint16_t) (backend.last_name_id + 1), name, value, val_len);
    return 0;
}

int settings_name_steq(const char *name, const char *key, const char **next)
{
    if (next != NULL) {
        *next = NULL;
    }
    size_t n = strlen(key);
    if (strncmp(name, key, n) != 0) {
        return 0;
    }
    if (name[n] == '/') {
        if (next != NULL) {
            *next = name + n + 1;
        }
        return 1;
    }
    return name[n] == '\0';
}

/* One catch-all handler records what a load applies: the full record name (the
 * fake lookup passes it whole) and the bytes it reads. */
static int record_set(const char *key, size_t len, settings_read_cb read_cb, void *cb_arg)
{
    int i = handler_calls < 8 ? handler_calls : 7;
    handler_calls++;
    snprintf(handled[i], sizeof(handled[i]), "%s", key);
    handled_len[i] = read_cb(cb_arg, handled_value[i], len < sizeof(handled_value[i]) ? len : 0);
    return reject_name != NULL && strcmp(key, reject_name) == 0 ? -EINVAL : 0;
}

static struct settings_handler_static catch_all = {.name = "", .h_set = record_set};

struct settings_handler_static *settings_parse_and_lookup(const char *name, const char **next)
{
    *next = name;
    return &catch_all;
}

int settings_commit_subtree(const char *subtree)
{
    commits++;
    snprintf(last_commit, sizeof(last_commit), "%s", subtree != NULL ? subtree : "");
    return 0;
}

int settings_load_subtree(const char *subtree)
{
    (void) subtree;
    stock_loads++;
    return 0;
}

int settings_load_subtree_direct(const char *subtree, settings_load_direct_cb cb, void *param)
{
    (void) subtree;
    (void) cb;
    (void) param;
    stock_loads++;
    return 0;
}

static int direct_cb(const char *key, size_t len, settings_read_cb read_cb, void *cb_arg, void *param)
{
    (void) key;
    (void) param;
    uint8_t bytes[96];
    int i = handler_calls < 8 ? handler_calls : 7;
    handler_calls++;
    handled_len[i] = read_cb(cb_arg, bytes, len < sizeof(bytes) ? len : 0);
    return ++direct_calls >= stop_direct_after ? direct_result : 0;
}

static void reset(void)
{
    memset(entries, 0, sizeof(entries));
    backend.last_name_id = NAMECNT;
    storage_present = true;
    dst = NULL;
    stock_loads = commits = handler_calls = direct_calls = 0;
    stop_direct_after = 1000;
    direct_result = 1;
    reject_name = NULL;
    last_commit[0] = '\0';
}

static const uint8_t key[8] = {1, 2, 3, 4, 5, 6, 7, 8};

static void owner_store(void)
{
    reset();
    record(0x8001, "bt/id", "id", 2);
    record(0x8002, "bt/keys/aabbccddeeff0", key, sizeof(key));
    record(0x8003, "omibond/policy", "\x02", 1);
    record(0x8004, "omi/muted", "\x00", 1);
}

/* Every entry still holds what owner_store() wrote: nothing was deleted,
 * rewritten or recounted. */
static bool owner_store_intact(void)
{
    uint16_t ids[] = {0x8001, 0x8002, 0x8003, 0x8004};
    for (unsigned i = 0; i < sizeof(ids) / sizeof(ids[0]); i++) {
        if (slot(ids[i], false) == NULL || slot(ids[i] + OFFSET, false) == NULL) {
            return false;
        }
    }
    struct entry *bond = slot(0x8002 + OFFSET, false);
    return stored_count() == 0x8004 && bond->len == sizeof(key) && memcmp(bond->data, key, sizeof(key)) == 0;
}

static void clear_faults(void)
{
    for (int i = 0; i < SLOTS; i++) {
        entries[i].fail = 0;
    }
}

static void test_reads(void)
{
    char name[BOND_STORE_KEY_NAME_LEN + 1];
    const uint8_t addr[6] = {0xff, 0xee, 0xdd, 0xcc, 0xbb, 0xaa};
    bond_store_key_name(addr, 0, name, sizeof(name));
    CHECK(strcmp(name, "bt/keys/aabbccddeeff0") == 0);
    bond_store_key_name(addr, 1, name, sizeof(name));
    CHECK(strcmp(name, "bt/keys/aabbccddeeff1") == 0);

    /* Nothing ever stored: a proven absence. */
    reset();
    CHECK(bond_store_count("bt/keys/") == 0);
    CHECK(bond_store_read("omibond/policy", NULL, 0) == -ENOENT);

    owner_store();
    CHECK(bond_store_count("bt/keys/") == 1);
    uint8_t value = 0;
    CHECK(bond_store_read("omibond/policy", &value, sizeof(value)) == 1 && value == 2);
    CHECK(bond_store_read("bt/keys/aabbccddeeff0", NULL, 0) == (ssize_t) sizeof(key));
    CHECK(bond_store_read("bt/keys/000000000000", NULL, 0) == -ENOENT);
    uint8_t part[2] = {0};
    CHECK(bond_store_read("bt/keys/aabbccddeeff0", part, sizeof(part)) == (ssize_t) sizeof(key) && part[1] == 2);
    uint8_t full[sizeof(key)] = {0};
    CHECK(bond_store_read("bt/keys/aabbccddeeff0", full, sizeof(full)) == (ssize_t) sizeof(key) &&
          memcmp(full, key, sizeof(key)) == 0);

    /* Mount succeeded, then reads fail: never "absent". */
    owner_store();
    fail(0x8002 + OFFSET, EIO); /* the bond's value */
    CHECK(bond_store_count("bt/keys/") == -EIO);
    CHECK(bond_store_read("bt/keys/aabbccddeeff0", NULL, 0) == -EIO);
    CHECK(bond_store_read("omibond/policy", &value, sizeof(value)) == 1); /* another record's value */

    owner_store();
    fail(0x8002, EIO); /* the bond's name: it could be any record */
    CHECK(bond_store_count("bt/keys/") == -EIO);
    CHECK(bond_store_read("omibond/policy", NULL, 0) == -EIO);
    owner_store();
    fail(0x8004, EIO); /* an unrelated name above the marker hides it */
    CHECK(bond_store_read("omibond/policy", &value, sizeof(value)) == -EIO);
    owner_store();
    fail(0x8001, EIO); /* and so does one below it */
    CHECK(bond_store_read("omibond/policy", &value, sizeof(value)) == -EIO);

    owner_store();
    fail(NAMECNT, EIO); /* the record count itself */
    CHECK(bond_store_count("bt/keys/") == -EIO);
    CHECK(bond_store_read("omibond/policy", NULL, 0) == -EIO);

    owner_store();
    uint16_t bad = 0x7fff;
    put(NAMECNT, &bad, sizeof(bad)); /* a count no save writes */
    CHECK(bond_store_count("bt/keys/") == -EIO);
    owner_store();
    put(NAMECNT, "\x01", 1); /* a truncated count */
    CHECK(bond_store_count("bt/keys/") == -EIO);

    /* Half-written records and free ids are absences, not errors. */
    owner_store();
    erase(0x8002 + OFFSET); /* name without value */
    CHECK(bond_store_count("bt/keys/") == 0);
    owner_store();
    erase(0x8002); /* value without name */
    CHECK(bond_store_count("bt/keys/") == 0);
    owner_store();
    erase(0x8003);
    erase(0x8003 + OFFSET); /* a deleted marker between records */
    CHECK(bond_store_read("omibond/policy", NULL, 0) == -ENOENT && bond_store_count("bt/keys/") == 1);

    /* A zero-length value is not a bond; an overlong name is corruption. */
    owner_store();
    record(0x8005, "bt/keys/1122334455660", "", 0);
    CHECK(bond_store_count("bt/keys/") == 1);
    owner_store();
    char longname[96];
    memset(longname, 'x', sizeof(longname) - 1);
    longname[sizeof(longname) - 1] = '\0';
    record(0x8006, longname, key, sizeof(key));
    CHECK(bond_store_count("bt/keys/") == -EIO);

    /* Several bonds are all counted; a duplicate name reads as its lowest id,
     * the copy a load applies last. */
    owner_store();
    record(0x8007, "bt/keys/1122334455660", key, sizeof(key));
    CHECK(bond_store_count("bt/keys/") == 2);
    CHECK(bond_store_count("bt/") == 3);
    record(0x8008, "omibond/policy", "\x01", 1);
    CHECK(bond_store_read("omibond/policy", &value, sizeof(value)) == 1 && value == 2);

    /* No NVS backend (SAFE on RAM settings). */
    owner_store();
    storage_present = false;
    CHECK(bond_store_count("bt/keys/") == -ENODEV);
    CHECK(bond_store_read("omibond/policy", NULL, 0) == -ENODEV);
}

static void test_loads(void)
{
    /* A clean store: the subtree's handlers run with full values, then its
     * commit; the stock NVS loader never runs. */
    owner_store();
    CHECK(bond_store_load_subtree("bt") == 0);
    CHECK(stock_loads == 0 && commits == 1 && strcmp(last_commit, "bt") == 0);
    CHECK(handler_calls == 2 && strcmp(handled[0], "bt/keys/aabbccddeeff0") == 0 && strcmp(handled[1], "bt/id") == 0);
    CHECK(handled_len[0] == (ssize_t) sizeof(key) && memcmp(handled_value[0], key, sizeof(key)) == 0);
    CHECK(owner_store_intact());
    owner_store();
    CHECK(bond_store_load_subtree("omi") == 0 && handler_calls == 1 && strcmp(handled[0], "omi/muted") == 0);

    /* The bond's value stops reading before the boot loads. The application
     * load never reads it; the Bluetooth load reports it, runs no handler and
     * no commit, and removes nothing. */
    owner_store();
    fail(0x8002 + OFFSET, EIO);
    CHECK(bond_store_load_subtree("omi") == 0 && handler_calls == 1);
    handler_calls = commits = 0;
    CHECK(bond_store_load_subtree("bt") == -EIO && handler_calls == 0 && commits == 0);
    CHECK(bond_store_load_subtree_direct("bt/keys", direct_cb, NULL) == -EIO && direct_calls == 0);
    CHECK(stock_loads == 0);
    clear_faults();
    CHECK(owner_store_intact() && bond_store_count("bt/keys/") == 1);
    CHECK(bond_store_load_subtree("bt") == 0 && handler_calls == 2);

    /* The bond's name stops reading: it could be in any subtree, so every load
     * fails, and nothing is removed. */
    owner_store();
    fail(0x8002, EIO);
    CHECK(bond_store_load_subtree("omi") == -EIO && bond_store_load_subtree("bt") == -EIO);
    CHECK(handler_calls == 0 && commits == 0 && stock_loads == 0);
    clear_faults();
    CHECK(owner_store_intact());

    /* Every record is read once: a value that would fail on a second read is
     * applied from the staged bytes, so the load completes as one snapshot. */
    owner_store();
    fail(0x8002 + OFFSET, EIO);
    slot(0x8002 + OFFSET, false)->fail_after = 1;
    CHECK(bond_store_load_subtree("bt") == 0 && commits == 1 && handler_calls == 2);
    CHECK(strcmp(handled[0], "bt/keys/aabbccddeeff0") == 0 && handled_len[0] == (ssize_t) sizeof(key) &&
          memcmp(handled_value[0], key, sizeof(key)) == 0);
    CHECK(slot(0x8002 + OFFSET, false)->reads == 1);
    clear_faults();
    CHECK(owner_store_intact());

    /* A read of one record returns the bytes its own walk read. */
    owner_store();
    fail(0x8002 + OFFSET, EIO);
    slot(0x8002 + OFFSET, false)->fail_after = 1;
    uint8_t copy[sizeof(key)] = {0};
    CHECK(bond_store_read("bt/keys/aabbccddeeff0", copy, sizeof(copy)) == (ssize_t) sizeof(key) &&
          memcmp(copy, key, sizeof(key)) == 0);
    clear_faults();

    /* A handler that rejects a bond, identity or IRK record is counted; other
     * rejections are only logged. The load itself completes, as stock does. */
    owner_store();
    reject_name = "bt/keys/aabbccddeeff0";
    CHECK(bond_store_load_subtree("bt") == 0 && bond_store_rejected() == 1 && commits == 1);
    reject_name = "omi/muted";
    CHECK(bond_store_load_subtree("omi") == 0 && bond_store_rejected() == 0);
    reject_name = "bt/id";
    CHECK(bond_store_load_subtree("bt") == 0 && bond_store_rejected() == 1);
    reject_name = NULL;
    CHECK(bond_store_load_subtree("bt") == 0 && bond_store_rejected() == 0);

    /* A record too large to read in one piece, or a subtree larger than the
     * staging area, fails the load before any handler runs. */
    owner_store();
    uint8_t large[600] = {0};
    record(0x8005, "bt/large", large, sizeof(large));
    CHECK(bond_store_load_subtree("bt") == -EMSGSIZE && handler_calls == 0 && commits == 0);
    owner_store();
    for (uint16_t id = 0x8005; id < 0x8005 + 70; id++) {
        char many[24];
        snprintf(many, sizeof(many), "omi/r%u", (unsigned int) id);
        record(id, many, "x", 1);
    }
    CHECK(bond_store_load_subtree("omi") == -ENOMEM && handler_calls == 0 && commits == 0);

    /* Half-written records and free ids are skipped, not errors, and stay. */
    owner_store();
    erase(0x8003); /* a value without its name */
    record(0x8006, "bt/keys/1122334455660", key, sizeof(key));
    erase(0x8006 + OFFSET); /* a name without its value */
    CHECK(bond_store_load_subtree("bt") == 0 && handler_calls == 2);
    CHECK(slot(0x8003 + OFFSET, false) != NULL && slot(0x8006, false) != NULL && stored_count() == 0x8006);

    /* Direct loads: the callback sees the subtree's records; asking to stop
     * ends the load without an error, a negative result is returned, and no
     * commit runs. */
    owner_store();
    stop_direct_after = 1;
    CHECK(bond_store_load_subtree_direct("bt", direct_cb, NULL) == 0 && direct_calls == 1 && commits == 0);
    owner_store();
    stop_direct_after = 1;
    direct_result = -EIO;
    CHECK(bond_store_load_subtree_direct("bt", direct_cb, NULL) == -EIO && direct_calls == 1 && commits == 0);

    /* The record count does not read: the load fails and later saves are
     * refused, because the backend may allocate ids that hold records. */
    owner_store();
    fail(NAMECNT, EIO);
    CHECK(bond_store_load_subtree("omi") == -EIO && handler_calls == 0);
    CHECK(settings_save_one("bt/hash", "h", 1) == -EROFS);
    clear_faults();
    CHECK(owner_store_intact() && bond_store_count("bt/keys/") == 1); /* reads still reach the partition */

    /* The backend took a failed count read at mount for an empty store: its
     * next save would overwrite the first record. Fail, and refuse saves. */
    owner_store();
    backend.last_name_id = NAMECNT;
    CHECK(bond_store_load_subtree("bt") == -EIO && handler_calls == 0 && commits == 0);
    CHECK(settings_save_one("bt/id", "id", 2) == -EROFS && owner_store_intact());

    /* No NVS behind settings (SAFE's RAM store): the stock loader, which has
     * nothing to prune there. */
    owner_store();
    storage_present = false;
    CHECK(bond_store_load_subtree("bt") == 0 && stock_loads == 1);
    CHECK(bond_store_load_subtree_direct("omi/bootstate", direct_cb, NULL) == 0 && stock_loads == 2);
}

int main(void)
{
    test_reads();
    test_loads();
    if (failures) {
        printf("%d bond store checks failed\n", failures);
        return 1;
    }
    puts("all bond store checks passed");
    return 0;
}
