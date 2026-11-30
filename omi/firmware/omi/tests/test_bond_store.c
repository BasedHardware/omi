/* Host test for src/bond_store.c: error-reporting reads of the settings_nvs
 * layout. The fake NVS stores entries by id exactly as Zephyr 3.7
 * settings_nvs does (count at 0x8000, name at id, value at id + 0x4000) and
 * fails chosen ids, so an unreadable record must surface as an error, never as
 * an absent bond. */
#include <errno.h>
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
#define SLOTS 64

struct entry {
    bool used;
    uint16_t id;
    uint8_t data[96];
    size_t len;
    int fail; /* nonzero: nvs_read returns this errno for the id */
};
static struct entry entries[SLOTS];
static struct nvs_fs fs;
static bool storage_present = true;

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
}

static void fail(uint16_t id, int err)
{
    slot(id, true)->fail = err;
}

static void erase(uint16_t id)
{
    struct entry *e = slot(id, false);
    if (e != NULL) {
        e->used = false;
    }
}

/* A settings record as settings_nvs_save() lays it out. */
static void record(uint16_t id, const char *name, const void *value, size_t len)
{
    uint16_t last = 0;
    struct entry *count = slot(NAMECNT, false);
    if (count != NULL) {
        memcpy(&last, count->data, sizeof(last));
    }
    if (id > last) {
        last = id;
        put(NAMECNT, &last, sizeof(last));
    }
    put(id + OFFSET, value, len);
    put(id, name, strlen(name));
}

ssize_t nvs_read(struct nvs_fs *f, uint16_t id, void *data, size_t len)
{
    (void) f;
    struct entry *e = slot(id, false);
    if (e == NULL) {
        return -ENOENT;
    }
    if (e->fail) {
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
    *storage = &fs;
    return 0;
}

static void reset(void)
{
    memset(entries, 0, sizeof(entries));
    storage_present = true;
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

int main(void)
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

    /* Mount succeeded, then reads fail: never "absent". */
    owner_store();
    fail(0x8002 + OFFSET, EIO); /* the bond's value */
    CHECK(bond_store_count("bt/keys/") == -EIO);
    CHECK(bond_store_read("bt/keys/aabbccddeeff0", NULL, 0) == -EIO);
    CHECK(bond_store_read("omibond/policy", &value, sizeof(value)) == 1); /* found above the failure */

    owner_store();
    fail(0x8002, EIO); /* the bond's name */
    CHECK(bond_store_count("bt/keys/") == -EIO);
    owner_store();
    fail(0x8004, EIO); /* an unrelated record above the marker hides it */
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
    record(0x8005,
           "bt/keys/112233445566"
           "0",
           "",
           0);
    CHECK(bond_store_count("bt/keys/") == 1);
    owner_store();
    char longname[96];
    memset(longname, 'x', sizeof(longname) - 1);
    longname[sizeof(longname) - 1] = '\0';
    record(0x8006, longname, key, sizeof(key));
    CHECK(bond_store_count("bt/keys/") == -EIO);

    /* Several bonds are all counted; the walk visits every record. */
    owner_store();
    record(0x8007, "bt/keys/1122334455660", key, sizeof(key));
    CHECK(bond_store_count("bt/keys/") == 2);
    CHECK(bond_store_count("bt/") == 3);

    /* No NVS backend (SAFE on RAM settings). */
    owner_store();
    storage_present = false;
    CHECK(bond_store_count("bt/keys/") == -ENODEV);
    CHECK(bond_store_read("omibond/policy", NULL, 0) == -ENODEV);

    if (failures) {
        printf("%d bond store checks failed\n", failures);
        return 1;
    }
    puts("all bond store checks passed");
    return 0;
}
