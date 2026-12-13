/* Host test for the pairing policy in src/lib/core/transport.c: admission of
 * protected traffic, bond migration, durable clear, the physical pairing
 * windows and SAFE recovery. run_ble_policy_tests.sh extracts the "Pairing
 * policy" block verbatim into pairing_policy.inc, and the production boot
 * loads (app_settings_init() from src/settings.c, ensure_local_ble_identity()
 * from transport.c) into boot_loads.inc, and links the real src/bond_store.c.
 * Settings writes and bond_store reads share one fake NVS laid out like
 * Zephyr's settings_nvs, with failure injection for unreadable records, lost
 * writes and reboots; the stock NVS loader is modelled as Zephyr runs it. The
 * fake host keeps a RAM key table, in the pinned host's key layout, that a
 * reboot reloads from that store. */
#include <errno.h>
#include <settings/settings_nvs.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#include <zephyr/fs/nvs.h>
#include <zephyr/settings/settings.h>

#include "../src/bond_store.h"
#include "../src/lib/core/pairing_window.h"

static int failures;
#define CHECK(cond)                                                                                                    \
    do {                                                                                                               \
        if (!(cond)) {                                                                                                 \
            printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);                                                     \
            failures++;                                                                                                \
        }                                                                                                              \
    } while (0)

bool transport_pairing_window_open(void);
bool transport_tap_opens_pairing(void);
int transport_clear_bonds(void);

/* Zephyr surface used by the block. */
#define ARG_UNUSED(x) (void) (x)
#define __fallthrough __attribute__((fallthrough))
static void log_sink(const char *fmt, ...)
{
    (void) fmt;
}
#define LOG_INF(...) log_sink(__VA_ARGS__)
#define LOG_WRN(...) log_sink(__VA_ARGS__)
#define LOG_ERR(...) log_sink(__VA_ARGS__)

typedef struct {
    int64_t ms;
} k_timeout_t;
#define K_MSEC(x) ((k_timeout_t){(x)})
static int64_t now_ms;
static int64_t k_uptime_get(void)
{
    return now_ms;
}
static int32_t k_sleep(k_timeout_t t)
{
    now_ms += t.ms;
    return 0;
}

struct k_spinlock {
    int unused;
};
typedef int k_spinlock_key_t;
#define k_spin_lock(l) ((void) (l), 0)
#define k_spin_unlock(l, k) ((void) (l), (void) (k))

struct k_work {
    void (*handler)(struct k_work *work);
    bool pending;
};
#define K_WORK_DEFINE(name, fn) struct k_work name = {fn, false}
static int k_work_submit(struct k_work *work)
{
    work->pending = true;
    return 1;
}
static void run_work(struct k_work *work)
{
    if (work->pending) {
        work->pending = false;
        work->handler(work);
    }
}

/* Fake NVS in the settings_nvs layout, shared by settings writes and the real
 * bond_store.c reads. */
#define NAMECNT 0x8000U
#define OFFSET 0x4000U
#define SLOTS 64
struct entry {
    bool used;
    uint16_t id;
    uint8_t data[200];
    size_t len;
    int fail;
};
static struct entry nvs[SLOTS];
static struct settings_nvs backend; /* last_name_id: the count the backend read at mount */
static struct settings_store *settings_dst;
static bool ram_settings;   /* SAFE on the RAM store: no NVS behind settings */
static int save_error;      /* a write is refused */
static bool lose_saves;     /* a write reports success but never lands */
static int corrupt_at = -1; /* a write lands with this byte changed */
static int delete_errors;   /* settings_delete() fails this many times */

static struct entry *slot(uint16_t id, bool create)
{
    for (int i = 0; i < SLOTS; i++) {
        if (nvs[i].used && nvs[i].id == id) {
            return &nvs[i];
        }
    }
    for (int i = 0; create && i < SLOTS; i++) {
        if (!nvs[i].used) {
            nvs[i] = (struct entry){.used = true, .id = id};
            return &nvs[i];
        }
    }
    if (create) {
        abort();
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

static void erase(uint16_t id)
{
    struct entry *e = slot(id, false);
    if (e != NULL) {
        e->used = false;
    }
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
    if (ram_settings) {
        return 0; /* the RAM store has no storage object */
    }
    *storage = settings_dst != NULL ? settings_dst->cs_itf->csi_storage_get(settings_dst) : &backend.cf_nvs;
    return 0;
}

void settings_dst_register(struct settings_store *cs)
{
    settings_dst = cs;
}

static uint16_t last_id(void)
{
    struct entry *e = slot(NAMECNT, false);
    uint16_t last = NAMECNT;
    if (e != NULL) {
        memcpy(&last, e->data, sizeof(last));
    }
    return last;
}

static void set_count(uint16_t last)
{
    put(NAMECNT, &last, sizeof(last));
    backend.last_name_id = last;
}

/* Zephyr 3.7 settings_nvs_load(), as the stock settings_load_subtree() runs
 * it: every record, whatever the subtree. An entry that does not read (an
 * error counts as missing) is taken for half of an interrupted save and both
 * entries are deleted; an empty top id lowers the stored count. */
static int stock_loads;
static void stock_nvs_load(void)
{
    stock_loads++;
    if (ram_settings) {
        return;
    }
    uint16_t last = last_id();
    for (uint16_t id = last; id > NAMECNT; id--) {
        char name[96];
        uint8_t probe;
        ssize_t rc1 = nvs_read(&backend.cf_nvs, id, name, sizeof(name));
        ssize_t rc2 = nvs_read(&backend.cf_nvs, id + OFFSET, &probe, sizeof(probe));
        if (rc1 > 0 && rc2 > 0) {
            continue; /* the handler would run here */
        }
        if (rc1 > 0 || rc2 > 0) {
            erase(id);
            erase(id + OFFSET);
        }
        if (id == last) {
            set_count(--last);
        }
    }
}

int settings_load_subtree(const char *subtree)
{
    (void) subtree;
    stock_nvs_load();
    return 0; /* the commit's result; load errors are dropped */
}

int settings_load_subtree_direct(const char *subtree, settings_load_direct_cb cb, void *param)
{
    (void) subtree;
    (void) cb;
    (void) param;
    stock_nvs_load();
    return 0;
}

/* Settings core doubles behind bond_store_load_subtree(). */
static int handler_calls, commits;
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

/* A catch-all handler: the host's own loading is modelled by reboot(). */
static int count_set(const char *key, size_t len, settings_read_cb read_cb, void *cb_arg)
{
    (void) key;
    uint8_t value[200];
    (void) read_cb(cb_arg, value, len < sizeof(value) ? len : sizeof(value));
    handler_calls++;
    return 0;
}

static struct settings_handler_static catch_all = {.name = "", .h_set = count_set};

struct settings_handler_static *settings_parse_and_lookup(const char *name, const char **next)
{
    *next = name;
    return &catch_all;
}

int settings_commit_subtree(const char *subtree)
{
    (void) subtree;
    commits++;
    return 0;
}

/* Name id of a record, 0 when absent (reads bypass failure injection). */
static uint16_t find(const char *name)
{
    for (uint16_t id = last_id(); id > NAMECNT; id--) {
        struct entry *e = slot(id, false);
        if (e != NULL && e->len == strlen(name) && memcmp(e->data, name, e->len) == 0 && slot(id + OFFSET, false)) {
            return id;
        }
    }
    return 0;
}

int settings_save_one(const char *name, const void *value, size_t len)
{
    if (ram_settings) {
        return strncmp(name, "bt/", 3) == 0 ? 0 : -EIO;
    }
    if (settings_dst != NULL) {
        return settings_dst->cs_itf->csi_save(settings_dst, name, value, len);
    }
    if (save_error) {
        return save_error;
    }
    if (lose_saves) {
        return 0;
    }
    uint16_t id = find(name);
    if (id == 0) {
        id = (uint16_t) (backend.last_name_id + 1);
        set_count(id);
        put(id, name, strlen(name));
    }
    put(id + OFFSET, value, len);
    if (corrupt_at >= 0 && (size_t) corrupt_at < len) {
        slot(id + OFFSET, false)->data[corrupt_at] ^= 0x5a;
    }
    return 0;
}

static int settings_delete(const char *name)
{
    if (delete_errors > 0) {
        delete_errors--;
        return -EIO;
    }
    uint16_t id = find(name);
    if (id) {
        erase(id);
        erase(id + OFFSET);
    }
    return 0;
}

static void fail_record(const char *name, int err)
{
    uint16_t id = find(name);
    if (id == 0) {
        abort();
    }
    slot(id + OFFSET, false)->fail = err; /* the value stops reading */
}

static void fail_name(const char *name, int err)
{
    uint16_t id = find(name);
    if (id == 0) {
        abort();
    }
    slot(id, false)->fail = err; /* the name stops reading: any record */
}

static int stored_keys_count(void)
{
    int count = 0;
    for (uint16_t id = last_id(); id > NAMECNT; id--) {
        struct entry *e = slot(id, false);
        count += e != NULL && slot(id + OFFSET, false) != NULL && e->len > 8 && memcmp(e->data, "bt/keys/", 8) == 0;
    }
    return count;
}

static int marker(void)
{
    uint16_t id = find("omibond/policy");
    struct entry *v = id ? slot(id + OFFSET, false) : NULL;
    return v == NULL ? -1 : (v->len == 1 ? v->data[0] : -2);
}

/* Host: addresses, connections and the RAM bond table. */
typedef struct {
    uint8_t val[6];
} bt_addr_t;
typedef struct {
    uint8_t type;
    bt_addr_t a;
} bt_addr_le_t;
#define BT_ID_DEFAULT 0
typedef enum {
    BT_SECURITY_L0,
    BT_SECURITY_L1,
    BT_SECURITY_L2,
    BT_SECURITY_L3,
} bt_security_t;

static bool bt_addr_le_eq(const bt_addr_le_t *a, const bt_addr_le_t *b)
{
    return a->type == b->type && memcmp(a->a.val, b->a.val, 6) == 0;
}

struct bt_bond_info {
    bt_addr_le_t addr;
};

/* The pinned host's key entry (subsys/bluetooth/host/keys.h with
 * CONFIG_BT_SMP_SC_PAIR_ONLY and no signing): a record holds the bytes from
 * storage_start, as bt_keys_store() writes them. */
struct bt_ltk {
    uint8_t rand[8];
    uint8_t ediv[2];
    uint8_t val[16];
};
struct bt_irk {
    uint8_t val[16];
    bt_addr_t rpa; /* a RAM cache of the peer's last resolved address */
};
struct bt_keys {
    uint8_t id;
    bt_addr_le_t addr;
    uint8_t state;
    uint8_t storage_start[0] __attribute__((aligned(sizeof(void *))));
    uint8_t enc_size;
    uint8_t flags;
    uint16_t keys;
    struct bt_ltk ltk;
    struct bt_irk irk;
};
#define BT_KEYS_STORAGE_LEN (sizeof(struct bt_keys) - offsetof(struct bt_keys, storage_start))
#define CONFIG_BT_SMP_SC_PAIR_ONLY 1

#define MAX_BONDS 4
static bt_addr_le_t ram_bonds[MAX_BONDS];
static struct bt_keys ram_keys[MAX_BONDS];
static int ram_bond_count;
static bool unpair_loses_delete;

/* The host holds a key for peer: a record's bytes, or none (a record that
 * was not loaded). */
static void add_ram_bond(const bt_addr_le_t *peer, const void *storage, size_t len)
{
    int i = ram_bond_count++;
    ram_bonds[i] = *peer;
    ram_keys[i] = (struct bt_keys){.addr = *peer};
    uint8_t *dst = (uint8_t *) &ram_keys[i] + offsetof(struct bt_keys, storage_start);
    memcpy(dst, storage, len < BT_KEYS_STORAGE_LEN ? len : BT_KEYS_STORAGE_LEN);
}

static struct bt_keys *bt_keys_find_addr(uint8_t id, const bt_addr_le_t *addr)
{
    (void) id;
    for (int i = 0; i < ram_bond_count; i++) {
        if (bt_addr_le_eq(&ram_bonds[i], addr)) {
            return &ram_keys[i];
        }
    }
    return NULL;
}

static void bt_foreach_bond(uint8_t id, void (*func)(const struct bt_bond_info *info, void *user_data), void *data)
{
    (void) id;
    for (int i = 0; i < ram_bond_count; i++) {
        struct bt_bond_info info = {.addr = ram_bonds[i]};
        func(&info, data);
    }
}

static void key_name(const bt_addr_le_t *peer, char *out, size_t len)
{
    bond_store_key_name(peer->a.val, peer->type, out, len);
}

static void forget_ram_bond(const bt_addr_le_t *peer)
{
    for (int i = 0; i < ram_bond_count; i++) {
        if (bt_addr_le_eq(&ram_bonds[i], peer)) {
            ram_bond_count--;
            ram_bonds[i] = ram_bonds[ram_bond_count];
            ram_keys[i] = ram_keys[ram_bond_count];
            return;
        }
    }
}

static int bt_unpair(uint8_t id, const bt_addr_le_t *addr)
{
    (void) id;
    for (int i = ram_bond_count - 1; i >= 0; i--) {
        bt_addr_le_t peer = ram_bonds[i];
        if (addr != NULL && !bt_addr_le_eq(&peer, addr)) {
            continue;
        }
        forget_ram_bond(&peer);
        if (!unpair_loses_delete && !ram_settings) {
            char name[BOND_STORE_KEY_NAME_LEN + 1];
            key_name(&peer, name, sizeof(name));
            uint16_t rid = find(name);
            if (rid) {
                erase(rid);
                erase(rid + OFFSET);
            }
        }
    }
    return 0;
}

static bool transport_has_bond(void)
{
    return ram_bond_count > 0;
}

struct bt_conn {
    int refs;
    bt_addr_le_t dst;
    bt_security_t sec;
};
static const bt_addr_le_t phone_a_addr = {.type = 1, .a = {{0x01, 0x02, 0x03, 0x04, 0x05, 0xc6}}};
static const bt_addr_le_t phone_b_addr = {.type = 1, .a = {{0x11, 0x12, 0x13, 0x14, 0x15, 0xd6}}};
static struct bt_conn phone_a = {.dst = {.type = 1, .a = {{0x01, 0x02, 0x03, 0x04, 0x05, 0xc6}}}};
static struct bt_conn phone_b = {.dst = {.type = 1, .a = {{0x11, 0x12, 0x13, 0x14, 0x15, 0xd6}}}};
static struct bt_conn *current;
static int retire_after = -1;
static int retire_polls;
static bool disconnect_requested;
static uint8_t disconnect_reason;
static int security_requests;
#define BT_HCI_ERR_AUTH_FAIL 0x05
#define BT_HCI_ERR_REMOTE_USER_TERM_CONN 0x13

static struct bt_conn *bt_conn_ref(struct bt_conn *conn)
{
    conn->refs++;
    return conn;
}

static void bt_conn_unref(struct bt_conn *conn)
{
    conn->refs--;
}

static bt_security_t bt_conn_get_security(const struct bt_conn *conn)
{
    return conn->sec;
}

static const bt_addr_le_t *bt_conn_get_dst(const struct bt_conn *conn)
{
    return &conn->dst;
}

static struct bt_conn *get_current_connection_ref(void)
{
    if (current != NULL && disconnect_requested && retire_after >= 0 && retire_polls++ >= retire_after) {
        current = NULL;
    }
    return current != NULL ? bt_conn_ref(current) : NULL;
}

static int bt_conn_disconnect(struct bt_conn *conn, uint8_t reason)
{
    (void) conn;
    disconnect_requested = true;
    disconnect_reason = reason;
    return 0;
}

static void request_link_encryption(struct bt_conn *conn)
{
    (void) conn;
    if (transport_has_bond() || transport_pairing_window_open()) {
        security_requests++;
    }
}

static int address_checks;
static void schedule_advertising_address_check(void)
{
    address_checks++;
}

/* GATT attributes and authorization. */
#define BT_GATT_PERM_READ (1U << 0)
#define BT_GATT_PERM_WRITE (1U << 1)
#define BT_GATT_PERM_READ_ENCRYPT (1U << 2)
#define BT_GATT_PERM_WRITE_ENCRYPT (1U << 3)
#define BT_GATT_PERM_READ_AUTHEN (1U << 4)
#define BT_GATT_PERM_WRITE_AUTHEN (1U << 5)
#define BT_GATT_PERM_READ_LESC (1U << 7)
#define BT_GATT_PERM_WRITE_LESC (1U << 8)
struct bt_uuid {
    uint32_t value;
};
struct bt_uuid_128 {
    struct bt_uuid uuid;
};
#define BT_UUID_128_ENCODE(w32, w1, w2, w3, w48) (w32)
#define BT_UUID_INIT_128(v)                                                                                            \
    {                                                                                                                  \
        .uuid = {(v) }                                                                                                 \
    }
static const struct bt_uuid uuid_primary = {0x2800}, uuid_secondary = {0x2801}, uuid_chrc = {0x2803},
                            uuid_ccc = {0x2902}, uuid_value = {0x1234};
#define BT_UUID_GATT_PRIMARY (&uuid_primary)
#define BT_UUID_GATT_SECONDARY (&uuid_secondary)
static int bt_uuid_cmp(const struct bt_uuid *a, const struct bt_uuid *b)
{
    return a->value == b->value ? 0 : 1;
}
struct bt_gatt_attr {
    const struct bt_uuid *uuid;
    void *user_data;
    uint16_t perm;
};
#define BT_GATT_ITER_CONTINUE 1
typedef uint8_t (*bt_gatt_attr_func_t)(const struct bt_gatt_attr *attr, uint16_t handle, void *user_data);
/* The registered table SAFE walks: set by the test. */
static struct bt_gatt_attr *gatt_db;
static size_t gatt_db_count;
static void bt_gatt_foreach_attr(uint16_t start, uint16_t end, bt_gatt_attr_func_t func, void *user_data)
{
    for (size_t i = 0; i < gatt_db_count; i++) {
        uint16_t handle = (uint16_t) (i + 1);
        if (handle >= start && handle <= end) {
            (void) func(&gatt_db[i], handle, user_data);
        }
    }
}
struct bt_gatt_authorization_cb {
    bool (*read_authorize)(struct bt_conn *conn, const struct bt_gatt_attr *attr);
    bool (*write_authorize)(struct bt_conn *conn, const struct bt_gatt_attr *attr);
};
static const struct bt_gatt_authorization_cb *gatt_auth;
static int bt_gatt_authorization_cb_register(const struct bt_gatt_authorization_cb *cb)
{
    if (cb == NULL) {
        gatt_auth = NULL;
        return 0;
    }
    if (gatt_auth != NULL) {
        return -EALREADY;
    }
    gatt_auth = cb;
    return 0;
}

static const struct bt_gatt_attr audio_ccc = {.perm = BT_GATT_PERM_READ_ENCRYPT | BT_GATT_PERM_WRITE_ENCRYPT};
static const struct bt_gatt_attr smp_char = {.perm = BT_GATT_PERM_WRITE_ENCRYPT};
static const struct bt_gatt_attr features_char = {.perm = BT_GATT_PERM_READ};

/* SMP and connection callbacks. */
enum bt_security_err {
    BT_SECURITY_ERR_SUCCESS,
    BT_SECURITY_ERR_AUTH_FAIL,
    BT_SECURITY_ERR_PIN_OR_KEY_MISSING,
    BT_SECURITY_ERR_OOB_NOT_AVAILABLE,
    BT_SECURITY_ERR_AUTH_REQUIREMENT,
    BT_SECURITY_ERR_PAIR_NOT_SUPPORTED,
    BT_SECURITY_ERR_PAIR_NOT_ALLOWED,
};
struct bt_conn_pairing_feat {
    uint8_t io_capability;
    uint8_t oob_data_flag;
    uint8_t auth_req;
    uint8_t max_enc_key_size;
    uint8_t init_key_dist;
    uint8_t resp_key_dist;
};
struct bt_conn_auth_cb {
    enum bt_security_err (*pairing_accept)(struct bt_conn *conn, const struct bt_conn_pairing_feat *const feat);
};
struct bt_conn_auth_info_cb {
    void (*pairing_complete)(struct bt_conn *conn, bool bonded);
    void (*pairing_failed)(struct bt_conn *conn, enum bt_security_err reason);
};
struct bt_conn_cb {
    void (*security_changed)(struct bt_conn *conn, bt_security_t level, enum bt_security_err err);
    void (*disconnected)(struct bt_conn *conn, uint8_t reason);
};
static const struct bt_conn_auth_cb *auth_cb;
static struct bt_conn_auth_info_cb *info_cb;
static struct bt_conn_cb *conn_cb;

/* Zephyr semantics: NULL unregisters, a second registration is -EALREADY. */
static int bt_conn_auth_cb_register(const struct bt_conn_auth_cb *cb)
{
    if (cb == NULL) {
        auth_cb = NULL;
        return 0;
    }
    if (auth_cb != NULL) {
        return -EALREADY;
    }
    auth_cb = cb;
    return 0;
}

static int bt_conn_auth_info_cb_register(struct bt_conn_auth_info_cb *cb)
{
    if (info_cb != NULL) {
        return -EALREADY;
    }
    info_cb = cb;
    return 0;
}

static int bt_conn_cb_register(struct bt_conn_cb *cb)
{
    if (conn_cb == cb) {
        return -EEXIST;
    }
    conn_cb = cb;
    return 0;
}

static enum bt_security_err admit_everything(struct bt_conn *conn, const struct bt_conn_pairing_feat *const feat)
{
    (void) conn;
    (void) feat;
    return BT_SECURITY_ERR_SUCCESS;
}

#include "pairing_policy.inc"

/* What the production boot loads use besides the settings core. */
#define CONFIG_BT_SETTINGS 1
#define CONFIG_BT_ID_MAX 1
static int identities;
static void bt_id_get(bt_addr_le_t *addrs, size_t *count)
{
    (void) addrs;
    *count = (size_t) identities;
}
static int bt_id_create(bt_addr_le_t *addr, uint8_t *irk)
{
    (void) addr;
    (void) irk;
    return identities++;
}
static int settings_subsys_init(void)
{
    return 0;
}
struct lsm6dsl_time_base {
    uint64_t epoch_s;
    uint32_t ts;
};
static uint8_t dim_light_ratio, mic_gain, muted;
static bool muted_loaded;
static uint64_t rtc_epoch;
static struct lsm6dsl_time_base lsm6dsl_time_base;

#include "boot_loads.inc"

static bool protected_open(struct bt_conn *conn)
{
    return gatt_auth->read_authorize(conn, &audio_ccc) && gatt_auth->write_authorize(conn, &audio_ccc) &&
           gatt_auth->write_authorize(conn, &smp_char) && link_admitted(conn);
}

static bool protected_closed(struct bt_conn *conn)
{
    return !gatt_auth->read_authorize(conn, &audio_ccc) && !gatt_auth->write_authorize(conn, &audio_ccc) &&
           !gatt_auth->write_authorize(conn, &smp_char) && !link_admitted(conn) &&
           gatt_auth->read_authorize(conn, &features_char);
}

/* Power cycle: RAM state is gone and the host reloads the bonds in flash. */
static void reboot(void)
{
    pairing_window = (pairing_window_t){0};
    if (admitted_conn != NULL) {
        bt_conn_unref(admitted_conn);
    }
    admitted_conn = NULL;
    pairing_conn = NULL;
    if (admission_conn != NULL) {
        bt_conn_unref(admission_conn);
    }
    admission_conn = NULL;
    admission_paired = false;
    admission_bonded = false;
    admission_work.pending = false;
    auth_cb = NULL;
    info_cb = NULL;
    conn_cb = NULL;
    gatt_auth = NULL;
    ram_bond_count = 0;
    for (int i = 0; i < SLOTS; i++) {
        nvs[i].fail = 0;
    }
    settings_dst = NULL;
    backend.last_name_id = last_id(); /* the mount reads the stored count */
    stock_loads = handler_calls = commits = identities = 0;
    for (uint16_t id = last_id(); id > NAMECNT; id--) {
        struct entry *e = slot(id, false);
        struct entry *v = slot(id + OFFSET, false);
        if (e == NULL || v == NULL || e->len != 21 || memcmp(e->data, "bt/keys/", 8) != 0) {
            continue;
        }
        bt_addr_le_t peer = {0};
        for (int i = 0; i < 6; i++) {
            char hex[3] = {(char) e->data[8 + 2 * i], (char) e->data[9 + 2 * i], 0};
            peer.a.val[5 - i] = (uint8_t) strtoul(hex, NULL, 16);
        }
        peer.type = (uint8_t) (e->data[20] - '0');
        add_ram_bond(&peer, v->data, v->len);
    }
    phone_a.sec = BT_SECURITY_L1;
    phone_b.sec = BT_SECURITY_L1;
    phone_a.refs = 0;
    phone_b.refs = 0;
    current = NULL;
    disconnect_requested = false;
    retire_after = -1;
    retire_polls = 0;
    save_error = 0;
    lose_saves = false;
    corrupt_at = -1;
    delete_errors = 0;
    unpair_loses_delete = false;
    ram_settings = false;
    now_ms += 1000;
}

static void factory(void)
{
    memset(nvs, 0, sizeof(nvs));
    reboot();
}

static bool boot_normal(void)
{
    reboot();
    CHECK(register_pairing_policy() == 0);
    set_enrollment_ready(complete_bond_migration());
    return enrollment_ready();
}

static enum bt_security_err pair_request(struct bt_conn *conn, uint8_t auth_req)
{
    struct bt_conn_pairing_feat feat = {.auth_req = auth_req};
    return auth_cb->pairing_accept(conn, &feat);
}

/* A phone pairs: the link encrypts while SMP runs, the host stores the key
 * (unless the write is lost) and reports completion. run_admission false
 * leaves the policy's check pending, as between the RX thread and the work. */
static void pair(struct bt_conn *conn, bool run_admission)
{
    current = conn;
    CHECK(pair_request(conn, PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_SUCCESS);
    conn->sec = BT_SECURITY_L2;
    conn_cb->security_changed(conn, BT_SECURITY_L2, BT_SECURITY_ERR_SUCCESS);
    run_work(&admission_work); /* encrypted mid-pairing: nothing to admit yet */
    CHECK(protected_closed(conn) && !disconnect_requested);
    /* A fresh LTK and IRK for every pairing, so a re-pair changes the key. */
    static uint8_t pairings;
    struct bt_keys made = {.enc_size = 16, .flags = 0x10 /* SC */, .keys = 0x22 /* LTK_P256 | IRK */};
    memset(made.ltk.val, 0xa0 + ++pairings, sizeof(made.ltk.val));
    memset(made.irk.val, 0x50 + pairings, sizeof(made.irk.val));
    made.irk.rpa = conn->dst.a;
    const uint8_t *storage = (const uint8_t *) &made + offsetof(struct bt_keys, storage_start);
    add_ram_bond(&conn->dst, storage, BT_KEYS_STORAGE_LEN);
    char name[BOND_STORE_KEY_NAME_LEN + 1];
    key_name(&conn->dst, name, sizeof(name));
    (void) settings_save_one(name, storage, BT_KEYS_STORAGE_LEN);
    info_cb->pairing_complete(conn, true);
    CHECK(protected_closed(conn)); /* until the stored bond is proven */
    if (run_admission) {
        run_work(&admission_work);
    }
}

/* A bonded phone reconnects and re-encrypts with its stored key. */
static void reconnect(struct bt_conn *conn, bool run_admission)
{
    current = conn;
    conn->sec = BT_SECURITY_L2;
    conn_cb->security_changed(conn, BT_SECURITY_L2, BT_SECURITY_ERR_SUCCESS);
    CHECK(protected_closed(conn));
    if (run_admission) {
        run_work(&admission_work);
    }
}

static void drop_link(struct bt_conn *conn)
{
    conn_cb->disconnected(conn, BT_HCI_ERR_REMOTE_USER_TERM_CONN);
    conn->sec = BT_SECURITY_L1;
    if (current == conn) {
        current = NULL;
    }
    disconnect_requested = false;
}

static void test_fresh_device_first_bond_after_reboot(void)
{
    factory();
    CHECK(boot_normal());
    CHECK(marker() == BOND_POLICY_DONE);
    CHECK(!transport_pairing_window_open());
    CHECK(pair_request(&phone_a, PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_PAIR_NOT_ALLOWED);
    CHECK(transport_tap_opens_pairing());
    CHECK(pair_request(&phone_a, 0) == BT_SECURITY_ERR_PAIR_NOT_ALLOWED); /* bonding is required */
    pair(&phone_a, true);
    CHECK(protected_open(&phone_a) && !disconnect_requested && !transport_pairing_window_open());
    CHECK(stored_keys_count() == 1);

    /* The first bond survives reboots, and each reconnect is admitted only
     * once its record is proven, never on encryption alone. */
    for (int i = 0; i < 2; i++) {
        drop_link(&phone_a);
        CHECK(protected_closed(&phone_a));
        CHECK(boot_normal() && ram_bond_count == 1 && !transport_pairing_window_open());
        reconnect(&phone_a, false);
        run_work(&admission_work);
        CHECK(protected_open(&phone_a));
    }
    CHECK(!transport_tap_opens_pairing()); /* bonded: a tap is only a tap */
    CHECK(pair_request(&phone_b, PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_PAIR_NOT_ALLOWED);
}

static void test_unstored_bond_never_admitted(void)
{
    factory();
    CHECK(boot_normal());
    CHECK(transport_tap_opens_pairing());
    lose_saves = true; /* the host's key write never lands */
    pair(&phone_a, true);
    CHECK(protected_closed(&phone_a));
    CHECK(disconnect_requested && disconnect_reason == BT_HCI_ERR_AUTH_FAIL && ram_bond_count == 0);
    CHECK(transport_pairing_window_open()); /* the phone may retry */
    CHECK(phone_a.refs == 0);

    /* A non-bonding completion is dropped the same way. */
    factory();
    CHECK(boot_normal());
    CHECK(transport_tap_opens_pairing());
    current = &phone_a;
    CHECK(pair_request(&phone_a, PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_SUCCESS);
    phone_a.sec = BT_SECURITY_L2;
    info_cb->pairing_complete(&phone_a, false);
    run_work(&admission_work);
    CHECK(protected_closed(&phone_a) && disconnect_requested);
}

static void test_unprovable_stored_bond_carries_nothing(void)
{
    factory();
    CHECK(boot_normal());
    CHECK(transport_tap_opens_pairing());
    pair(&phone_a, true);
    drop_link(&phone_a);

    /* Reconnect while the record reads back an error: closed, the bond kept. */
    CHECK(boot_normal());
    char name[BOND_STORE_KEY_NAME_LEN + 1];
    key_name(&phone_a_addr, name, sizeof(name));
    fail_record(name, EIO);
    reconnect(&phone_a, true);
    CHECK(protected_closed(&phone_a) && disconnect_requested && disconnect_reason == BT_HCI_ERR_AUTH_FAIL);
    CHECK(stored_keys_count() == 1 && ram_bond_count == 1);
    drop_link(&phone_a);

    /* A host key whose record is gone: closed. */
    CHECK(boot_normal());
    uint16_t id = find(name);
    erase(id);
    erase(id + OFFSET);
    reconnect(&phone_a, true);
    CHECK(protected_closed(&phone_a) && disconnect_requested);
    drop_link(&phone_a);

    /* Phone B, encrypted with no bond of its own, is never admitted. */
    factory();
    CHECK(boot_normal());
    CHECK(transport_tap_opens_pairing());
    pair(&phone_a, true);
    phone_b.sec = BT_SECURITY_L2;
    conn_cb->security_changed(&phone_b, BT_SECURITY_L2, BT_SECURITY_ERR_SUCCESS);
    run_work(&admission_work);
    CHECK(protected_closed(&phone_b) && protected_open(&phone_a));
}

static void test_disconnect_revokes_admission(void)
{
    factory();
    CHECK(boot_normal());
    CHECK(transport_tap_opens_pairing());
    pair(&phone_a, true);
    CHECK(protected_open(&phone_a));
    drop_link(&phone_a);
    CHECK(protected_closed(&phone_a) && phone_a.refs == 0);
    /* Re-encrypting on the same object needs a fresh proof. */
    reconnect(&phone_a, false);
    CHECK(protected_closed(&phone_a));
    run_work(&admission_work);
    CHECK(protected_open(&phone_a));
}

static void test_window_expires_and_tap_asks_connected_phone(void)
{
    factory();
    CHECK(boot_normal());
    current = &phone_a;
    int requests = security_requests;
    CHECK(transport_tap_opens_pairing());
    CHECK(security_requests == requests + 1 && phone_a.refs == 0);
    now_ms += PAIRING_WINDOW_NORMAL_MS;
    CHECK(!transport_pairing_window_open());
    CHECK(pair_request(&phone_a, PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_PAIR_NOT_ALLOWED);
}

static void put_legacy_bond(void)
{
    char name[BOND_STORE_KEY_NAME_LEN + 1];
    key_name(&phone_b_addr, name, sizeof(name));
    CHECK(settings_save_one(name, "old-key", 7) == 0); /* 3.0.18 persisted keys */
}

static void test_migration(void)
{
    factory();
    put_legacy_bond();
    CHECK(boot_normal());
    CHECK(stored_keys_count() == 0 && ram_bond_count == 0 && marker() == BOND_POLICY_DONE);

    /* Interrupted before the delete lands: PENDING stays, nothing opens, and
     * the next boot finishes the job. */
    factory();
    put_legacy_bond();
    reboot();
    CHECK(register_pairing_policy() == 0);
    unpair_loses_delete = true;
    delete_errors = 5;
    set_enrollment_ready(complete_bond_migration());
    CHECK(!enrollment_ready() && marker() == BOND_POLICY_PENDING && stored_keys_count() == 1);
    CHECK(!transport_tap_opens_pairing());
    CHECK(boot_normal() && stored_keys_count() == 0 && marker() == BOND_POLICY_DONE);

    /* The host loses the delete: the by-name delete repairs it. */
    factory();
    put_legacy_bond();
    reboot();
    CHECK(register_pairing_policy() == 0);
    unpair_loses_delete = true;
    set_enrollment_ready(complete_bond_migration());
    CHECK(enrollment_ready() && stored_keys_count() == 0 && marker() == BOND_POLICY_DONE);

    /* DONE never lands: enrollment stays closed, the next boot completes. */
    factory();
    reboot();
    CHECK(register_pairing_policy() == 0);
    CHECK(settings_save_one("omibond/policy", &(uint8_t){BOND_POLICY_PENDING}, 1) == 0);
    lose_saves = true;
    set_enrollment_ready(complete_bond_migration());
    CHECK(!enrollment_ready() && marker() == BOND_POLICY_PENDING && !transport_tap_opens_pairing());
    CHECK(boot_normal() && marker() == BOND_POLICY_DONE);

    /* PENDING cannot be written: nothing is cleared. */
    factory();
    put_legacy_bond();
    reboot();
    CHECK(register_pairing_policy() == 0);
    save_error = -ENOSPC;
    set_enrollment_ready(complete_bond_migration());
    CHECK(!enrollment_ready() && marker() == -1 && stored_keys_count() == 1);
}

static void test_unreadable_store_is_not_absence(void)
{
    /* Mount succeeded, then reads fail. A record name that does not read could
     * be the marker: it cannot be proven absent, so nothing starts or clears. */
    factory();
    put_legacy_bond();
    reboot();
    CHECK(register_pairing_policy() == 0);
    char name[BOND_STORE_KEY_NAME_LEN + 1];
    key_name(&phone_b_addr, name, sizeof(name));
    fail_name(name, EIO);
    set_enrollment_ready(complete_bond_migration());
    CHECK(!enrollment_ready() && marker() == -1 && stored_keys_count() == 1 && !transport_tap_opens_pairing());

    /* A legacy bond whose key stopped reading is still deleted by name, and
     * DONE is written only once the recount proves no bond is left. */
    factory();
    put_legacy_bond();
    reboot();
    CHECK(register_pairing_policy() == 0);
    unpair_loses_delete = true;
    fail_record(name, EIO);
    set_enrollment_ready(complete_bond_migration());
    CHECK(enrollment_ready() && marker() == BOND_POLICY_DONE && stored_keys_count() == 0);

    /* With PENDING already written, the same failure stops the deletion
     * proof: PENDING stays and DONE is never written. */
    factory();
    put_legacy_bond();
    CHECK(settings_save_one("omibond/policy", &(uint8_t){BOND_POLICY_PENDING}, 1) == 0);
    reboot();
    CHECK(register_pairing_policy() == 0);
    unpair_loses_delete = true;
    fail_record(name, EIO);
    delete_errors = 5;
    set_enrollment_ready(complete_bond_migration());
    CHECK(!enrollment_ready() && marker() == BOND_POLICY_PENDING && !transport_tap_opens_pairing());
    CHECK(boot_normal() && marker() == BOND_POLICY_DONE && stored_keys_count() == 0); /* readable again */

    /* An unreadable marker keeps the owner's bond and enrollment closed. */
    factory();
    CHECK(boot_normal());
    CHECK(transport_tap_opens_pairing());
    pair(&phone_a, true);
    drop_link(&phone_a);
    reboot();
    CHECK(register_pairing_policy() == 0);
    fail_record("omibond/policy", EIO);
    set_enrollment_ready(complete_bond_migration());
    CHECK(!enrollment_ready() && stored_keys_count() == 1 && ram_bond_count == 1);
    CHECK(transport_clear_bonds() == -EIO && stored_keys_count() == 1);

    /* Corrupt marker values: wrong length, unknown value. */
    reboot();
    CHECK(settings_save_one("omibond/policy", "\x02\x02", 2) == 0);
    CHECK(!boot_normal() && stored_keys_count() == 1);
    CHECK(settings_save_one("omibond/policy", "\x07", 1) == 0);
    CHECK(!boot_normal() && stored_keys_count() == 1);
    CHECK(settings_save_one("omibond/policy", "\x02", 1) == 0);
    CHECK(boot_normal() && stored_keys_count() == 1 && ram_bond_count == 1);

    /* A clear that cannot read a record name is not acknowledged: that
     * record could be a bond. */
    current = NULL;
    unpair_loses_delete = true;
    key_name(&phone_a_addr, name, sizeof(name));
    fail_name(name, EIO);
    CHECK(transport_clear_bonds() == -EIO && !transport_pairing_window_open());

    /* A bond whose key stopped reading is deleted by name, and the clear is
     * acknowledged once the recount proves none is left. */
    reboot();
    register_pairing_policy();
    unpair_loses_delete = true;
    fail_record(name, EIO);
    CHECK(transport_clear_bonds() == 0 && stored_keys_count() == 0 && transport_pairing_window_open());
}

static void test_manual_clear(void)
{
    factory();
    CHECK(boot_normal());
    CHECK(transport_tap_opens_pairing());
    pair(&phone_a, true);

    /* A link that never retires keeps the bond and opens nothing. */
    retire_after = -1;
    CHECK(transport_clear_bonds() == -ETIMEDOUT);
    CHECK(stored_keys_count() == 1 && ram_bond_count == 1 && !transport_pairing_window_open());
    CHECK(protected_closed(&phone_a)); /* the retiring link lost admission */

    /* A delete that cannot be proven reports failure and opens nothing. */
    current = NULL;
    unpair_loses_delete = true;
    delete_errors = 5;
    CHECK(transport_clear_bonds() == -EIO);
    CHECK(stored_keys_count() == 1 && !transport_pairing_window_open());

    /* The exact reset: link retired, deletion durable, then the window. */
    unpair_loses_delete = false;
    delete_errors = 0;
    ram_bond_count = 0;
    add_ram_bond(&phone_a_addr, &(uint8_t){0}, 0);
    current = &phone_a;
    disconnect_requested = false;
    retire_after = 3;
    retire_polls = 0;
    CHECK(transport_clear_bonds() == 0);
    CHECK(disconnect_reason == BT_HCI_ERR_REMOTE_USER_TERM_CONN && current == NULL);
    CHECK(stored_keys_count() == 0 && ram_bond_count == 0 && transport_pairing_window_open());
    CHECK(phone_a.refs == 0);

    /* An admission held without a current connection (the transport dropped
     * its pointer before the policy saw the disconnect) is revoked too. */
    disconnect_requested = false;
    pair(&phone_b, true);
    CHECK(protected_open(&phone_b));
    current = NULL;
    CHECK(transport_clear_bonds() == 0);
    CHECK(protected_closed(&phone_b) && stored_keys_count() == 0);

    /* Phone B enrolls and survives a reboot; phone A cannot take it back. */
    disconnect_requested = false;
    pair(&phone_b, true);
    CHECK(protected_open(&phone_b));
    drop_link(&phone_b);
    CHECK(boot_normal() && stored_keys_count() == 1 && !transport_pairing_window_open());
    CHECK(pair_request(&phone_a, PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_PAIR_NOT_ALLOWED);
    reconnect(&phone_b, true);
    CHECK(protected_open(&phone_b));
}

/* SAFE (docs/safe-mode.md) keeps its update channel open and makes no bond:
 * it opens the SMP service alone, refuses every pairing, runs no admission and
 * leaves the stored bond exactly as it found it. */
static void test_safe_recovery(void)
{
    static const struct bt_conn_auth_cb other = {.pairing_accept = admit_everything};
    static struct bt_uuid smp_uuid = {0x8d53dc1d}, audio_uuid = {0x19b10000}, storage_uuid = {0x30295780};
    const uint16_t enc_rw = BT_GATT_PERM_READ_ENCRYPT | BT_GATT_PERM_WRITE_ENCRYPT;
    /* As built: audio before the SMP service, storage after it. */
    struct bt_gatt_attr built[] = {
        {&uuid_primary, &audio_uuid, BT_GATT_PERM_READ},
        {&uuid_chrc, NULL, BT_GATT_PERM_READ},
        {&uuid_value, NULL, BT_GATT_PERM_READ_ENCRYPT},
        {&uuid_ccc, NULL, enc_rw},
        {&uuid_primary, &smp_uuid, BT_GATT_PERM_READ},
        {&uuid_chrc, NULL, BT_GATT_PERM_READ},
        {&uuid_value, NULL, BT_GATT_PERM_WRITE_ENCRYPT},
        {&uuid_ccc, NULL, enc_rw},
        {&uuid_secondary, &storage_uuid, BT_GATT_PERM_READ},
        {&uuid_value, NULL, enc_rw | BT_GATT_PERM_READ_AUTHEN | BT_GATT_PERM_WRITE_LESC},
    };
    struct bt_gatt_attr db[sizeof(built) / sizeof(built[0])];

    factory();
    CHECK(boot_normal());
    CHECK(transport_tap_opens_pairing());
    pair(&phone_a, true);
    drop_link(&phone_a);

    /* Automatic SAFE with the stored bond loaded. Whatever was registered
     * before is replaced, and neither admission nor GATT authorization runs. */
    reboot();
    memcpy(db, built, sizeof(db));
    gatt_db = db;
    gatt_db_count = sizeof(db) / sizeof(db[0]);
    CHECK(bt_conn_auth_cb_register(&other) == 0);
    CHECK(register_recovery_pairing_policy() == 0);
    CHECK(auth_cb == &pairing_auth_callbacks && gatt_auth == NULL && conn_cb == NULL && info_cb == NULL);

    /* Only the SMP service opens; its declarations keep their plain read. */
    CHECK(open_recovery_update_channel() == 0);
    CHECK(db[4].perm == BT_GATT_PERM_READ && db[5].perm == BT_GATT_PERM_READ);
    CHECK(db[6].perm == BT_GATT_PERM_WRITE);
    CHECK(db[7].perm == (BT_GATT_PERM_READ | BT_GATT_PERM_WRITE));
    for (int i = 0; i < 4; i++) {
        CHECK(db[i].perm == built[i].perm);
    }
    CHECK(db[8].perm == built[8].perm && db[9].perm == built[9].perm);
    CHECK(open_recovery_update_channel() == 0); /* idempotent */
    CHECK(db[6].perm == BT_GATT_PERM_WRITE && db[9].perm == built[9].perm);

    /* Nobody pairs in SAFE: not a new phone, not the owner's, and a tap
     * opens nothing. */
    CHECK(pair_request(&phone_b, PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_PAIR_NOT_ALLOWED);
    CHECK(pair_request(&phone_a, PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_PAIR_NOT_ALLOWED);
    CHECK(!transport_tap_opens_pairing() && !transport_pairing_window_open() && !enrollment_ready());
    CHECK(pairing_conn == NULL && admitted_conn == NULL && !disconnect_requested);
    CHECK(stored_keys_count() == 1 && ram_bond_count == 1 && marker() == BOND_POLICY_DONE);

    /* SAFE on RAM keys (charger hold, or the settings guard tripped): no bond
     * was loaded, still nobody pairs, and flash is untouched. */
    reboot();
    ram_settings = true;
    ram_bond_count = 0;
    CHECK(register_recovery_pairing_policy() == 0);
    CHECK(pair_request(&phone_b, PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_PAIR_NOT_ALLOWED);
    CHECK(!transport_tap_opens_pairing() && !transport_pairing_window_open());
    ram_settings = false;
    CHECK(stored_keys_count() == 1 && marker() == BOND_POLICY_DONE);

    /* A table without the SMP service is reported and nothing is changed. */
    memcpy(db, built, sizeof(db));
    gatt_db_count = 4;
    CHECK(open_recovery_update_channel() == -ENOENT);
    for (int i = 0; i < 4; i++) {
        CHECK(db[i].perm == built[i].perm);
    }
    gatt_db = NULL;
    gatt_db_count = 0;

    /* Back in normal mode SMP needs the admitted owner again. */
    CHECK(boot_normal() && ram_bond_count == 1);
    current = &phone_b;
    CHECK(protected_closed(&phone_b));
    reconnect(&phone_a, true);
    CHECK(protected_open(&phone_a));
}

static void test_registration(void)
{
    static const struct bt_conn_auth_cb other = {.pairing_accept = admit_everything};
    static const struct bt_gatt_authorization_cb open_gatt = {0};
    factory();
    reboot();
    CHECK(bt_conn_auth_cb_register(&other) == 0);
    CHECK(bt_gatt_authorization_cb_register(&open_gatt) == 0);
    CHECK(register_pairing_policy() == 0);
    CHECK(auth_cb == &pairing_auth_callbacks && gatt_auth == &gatt_authorization && conn_cb == &policy_conn_callbacks);
    CHECK(register_pairing_policy() == 0); /* idempotent */
    set_enrollment_ready(complete_bond_migration());
    CHECK(pair_request(&phone_a, PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_PAIR_NOT_ALLOWED);
}

/* The production boot loads, app_settings_init() (the "omi" subtree) and
 * ensure_local_ble_identity() (the "bt" subtree, in normal mode and in
 * automatic SAFE on a mounted partition), meet a bond record that stopped
 * reading. Neither prunes it; the Bluetooth load reports it, so transport
 * start leaves enrollment closed, and migration never completes over it. */
static void test_boot_loads_keep_unreadable_bonds(void)
{
    char owner[BOND_STORE_KEY_NAME_LEN + 1];
    key_name(&phone_a_addr, owner, sizeof(owner));
    factory();
    CHECK(boot_normal());
    CHECK(transport_tap_opens_pairing());
    pair(&phone_a, true);
    drop_link(&phone_a);

    reboot();
    fail_record(owner, EIO);
    CHECK(app_settings_init() == 0 && muted == 0); /* the app subtree never reads it */
    CHECK(stored_keys_count() == 1);
    int app_commits = commits;
    CHECK(ensure_local_ble_identity() == -EIO && commits == app_commits && identities == 0);
    CHECK(stored_keys_count() == 1 && stock_loads == 0);
    CHECK(boot_normal() && ram_bond_count == 1); /* reads again: the owner's bond */
    reconnect(&phone_a, true);
    CHECK(protected_open(&phone_a));
    drop_link(&phone_a);

    /* A name that stops reading could be any record: both loads fail, and the
     * stored mute state is unknown, so capture stays muted. */
    reboot();
    fail_name(owner, EIO);
    CHECK(app_settings_init() == -EIO && muted == 1);
    CHECK(ensure_local_ble_identity() == -EIO && stored_keys_count() == 1);

    /* A legacy bond that stopped reading on the first hardened boot: the boot
     * loads keep it and report it, so transport start leaves migration and
     * enrollment alone. A later boot that reads it migrates it. */
    factory();
    put_legacy_bond();
    reboot();
    char legacy[BOND_STORE_KEY_NAME_LEN + 1];
    key_name(&phone_b_addr, legacy, sizeof(legacy));
    fail_record(legacy, EIO);
    CHECK(app_settings_init() == 0 && ensure_local_ble_identity() == -EIO && stored_keys_count() == 1);
    CHECK(marker() == -1);
    CHECK(boot_normal() && marker() == BOND_POLICY_DONE && stored_keys_count() == 0);

    /* Clean store: the Bluetooth subtree loads and commits; nothing pruned. */
    reboot();
    CHECK(ensure_local_ble_identity() == 0 && commits == 1 && identities == 1 && stock_loads == 0);
}

/* Admission needs the stored record to hold the key the link uses, field by
 * field, not just a record of the right name. */
static void test_admission_compares_the_stored_key(void)
{
    char owner[BOND_STORE_KEY_NAME_LEN + 1];
    key_name(&phone_a_addr, owner, sizeof(owner));
    factory();
    CHECK(boot_normal());
    CHECK(transport_tap_opens_pairing());
    pair(&phone_a, true);
    CHECK(protected_open(&phone_a));
    drop_link(&phone_a);

    /* The host refreshes the IRK's RPA cache in RAM only: still the same key. */
    CHECK(boot_normal());
    ram_keys[0].irk.rpa.val[0] ^= 0xff;
    reconnect(&phone_a, true);
    CHECK(protected_open(&phone_a));
    drop_link(&phone_a);

    /* A record of the right size that holds another LTK: closed, record kept. */
    struct bt_keys other = ram_keys[0];
    other.ltk.val[7] ^= 0x01;
    const uint8_t *other_storage = (const uint8_t *) &other + offsetof(struct bt_keys, storage_start);
    CHECK(settings_save_one(owner, other_storage, BT_KEYS_STORAGE_LEN) == 0);
    reconnect(&phone_a, true);
    CHECK(protected_closed(&phone_a) && disconnect_requested && disconnect_reason == BT_HCI_ERR_AUTH_FAIL);
    CHECK(stored_keys_count() == 1 && ram_bond_count == 1);
    drop_link(&phone_a);

    /* Another IRK, or other key properties: closed. */
    other = ram_keys[0];
    other.irk.val[0] ^= 0x01;
    CHECK(settings_save_one(owner, other_storage, BT_KEYS_STORAGE_LEN) == 0);
    reconnect(&phone_a, true);
    CHECK(protected_closed(&phone_a) && disconnect_requested);
    drop_link(&phone_a);
    other = ram_keys[0];
    other.flags = 0;
    CHECK(settings_save_one(owner, other_storage, BT_KEYS_STORAGE_LEN) == 0);
    reconnect(&phone_a, true);
    CHECK(protected_closed(&phone_a) && disconnect_requested);
    drop_link(&phone_a);

    /* A truncated record, and one whose value stopped reading: closed, kept. */
    CHECK(settings_save_one(owner, other_storage, BT_KEYS_STORAGE_LEN - 1) == 0);
    reconnect(&phone_a, true);
    CHECK(protected_closed(&phone_a) && disconnect_requested && stored_keys_count() == 1);
    drop_link(&phone_a);
    CHECK(boot_normal());
    fail_record(owner, EIO);
    reconnect(&phone_a, true);
    CHECK(protected_closed(&phone_a) && disconnect_requested && stored_keys_count() == 1 && ram_bond_count == 1);
    drop_link(&phone_a);

    /* A new bond whose stored copy is not the key it made is dropped from the
     * host and the link, so the phone pairs again. */
    factory();
    CHECK(boot_normal());
    CHECK(transport_tap_opens_pairing());
    corrupt_at = (int) (offsetof(struct bt_keys, ltk.val) - offsetof(struct bt_keys, storage_start));
    pair(&phone_a, true);
    CHECK(protected_closed(&phone_a) && disconnect_requested && ram_bond_count == 0);
}

int main(void)
{
    test_fresh_device_first_bond_after_reboot();
    test_unstored_bond_never_admitted();
    test_unprovable_stored_bond_carries_nothing();
    test_disconnect_revokes_admission();
    test_window_expires_and_tap_asks_connected_phone();
    test_migration();
    test_unreadable_store_is_not_absence();
    test_manual_clear();
    test_safe_recovery();
    test_registration();
    test_boot_loads_keep_unreadable_bonds();
    test_admission_compares_the_stored_key();
    if (failures) {
        printf("%d bond policy checks failed\n", failures);
        return 1;
    }
    puts("all bond policy checks passed");
    return 0;
}
