/* Host test for the pairing policy in src/lib/core/transport.c: admission of
 * protected traffic, bond migration, durable clear, the physical pairing
 * windows and SAFE recovery. run_ble_policy_tests.sh extracts the "Pairing
 * policy" block verbatim into pairing_policy.inc and links the real
 * src/bond_store.c. Settings writes and bond_store reads share one fake NVS
 * laid out like Zephyr's settings_nvs, with failure injection for unreadable
 * records, lost writes and reboots; the fake host keeps a RAM bond table that
 * a reboot reloads from that store. */
#include <errno.h>
#include <stdarg.h>
#include <stdbool.h>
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
    uint8_t data[80];
    size_t len;
    int fail;
};
static struct entry nvs[SLOTS];
static struct nvs_fs fs;
static bool ram_settings; /* SAFE on the RAM store: no NVS behind settings */
static int save_error;    /* a write is refused */
static bool lose_saves;   /* a write reports success but never lands */
static int delete_errors; /* settings_delete() fails this many times */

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
    *storage = &fs;
    return 0;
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

static int settings_save_one(const char *name, const void *value, size_t len)
{
    if (ram_settings) {
        return strncmp(name, "bt/", 3) == 0 ? 0 : -EIO;
    }
    if (save_error) {
        return save_error;
    }
    if (lose_saves) {
        return 0;
    }
    uint16_t id = find(name);
    if (id == 0) {
        id = (uint16_t) (last_id() + 1);
        put(NAMECNT, &id, sizeof(id));
        put(id, name, strlen(name));
    }
    put(id + OFFSET, value, len);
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
    slot(id + OFFSET, false)->fail = err;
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

#define MAX_BONDS 4
static bt_addr_le_t ram_bonds[MAX_BONDS];
static int ram_bond_count;
static bool unpair_loses_delete;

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
            ram_bonds[i] = ram_bonds[--ram_bond_count];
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
struct bt_gatt_attr {
    uint16_t perm;
};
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

static bool fallback;
static bool settings_fallback_active(void)
{
    return fallback;
}

static bool manual_entry;
static bool safe_mode_manual_entry(void)
{
    return manual_entry;
}

#include "pairing_policy.inc"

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
    for (uint16_t id = last_id(); id > NAMECNT; id--) {
        struct entry *e = slot(id, false);
        if (e == NULL || !slot(id + OFFSET, false) || e->len != 21 || memcmp(e->data, "bt/keys/", 8) != 0) {
            continue;
        }
        bt_addr_le_t peer = {0};
        for (int i = 0; i < 6; i++) {
            char hex[3] = {(char) e->data[8 + 2 * i], (char) e->data[9 + 2 * i], 0};
            peer.a.val[5 - i] = (uint8_t) strtoul(hex, NULL, 16);
        }
        peer.type = (uint8_t) (e->data[20] - '0');
        ram_bonds[ram_bond_count++] = peer;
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
    delete_errors = 0;
    unpair_loses_delete = false;
    manual_entry = false;
    fallback = false;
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
    ram_bonds[ram_bond_count++] = conn->dst;
    char name[BOND_STORE_KEY_NAME_LEN + 1];
    key_name(&conn->dst, name, sizeof(name));
    (void) settings_save_one(name, "ltk-and-irk", 11);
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
    /* Mount succeeded, then reads fail. An unreadable legacy bond record
     * means the marker cannot be proven absent: nothing starts or clears. */
    factory();
    put_legacy_bond();
    reboot();
    CHECK(register_pairing_policy() == 0);
    char name[BOND_STORE_KEY_NAME_LEN + 1];
    key_name(&phone_b_addr, name, sizeof(name));
    fail_record(name, EIO);
    set_enrollment_ready(complete_bond_migration());
    CHECK(!enrollment_ready() && marker() == -1 && stored_keys_count() == 1 && !transport_tap_opens_pairing());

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

    /* A clear whose recount cannot be read is not acknowledged. */
    current = NULL;
    unpair_loses_delete = true;
    key_name(&phone_a_addr, name, sizeof(name));
    fail_record(name, EIO);
    CHECK(transport_clear_bonds() == -EIO && !transport_pairing_window_open());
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
    ram_bonds[0] = phone_a_addr;
    ram_bond_count = 1;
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

static void test_safe_recovery(void)
{
    factory();
    CHECK(boot_normal());
    CHECK(transport_tap_opens_pairing());
    pair(&phone_a, true);
    drop_link(&phone_a);

    /* Automatic SAFE on the stored bond: no window; the owner's reconnect is
     * admitted once its record is proven. */
    reboot();
    CHECK(register_pairing_policy() == 0);
    safe_recovery_enrollment();
    CHECK(!enrollment_ready() && !transport_pairing_window_open());
    CHECK(pair_request(&phone_b, PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_PAIR_NOT_ALLOWED);
    reconnect(&phone_a, true);
    CHECK(protected_open(&phone_a));
    drop_link(&phone_a);

    /* Charger hold: RAM settings, the stored bond untouched, one phone
     * admitted for this session only. */
    reboot();
    manual_entry = true;
    fallback = true;
    ram_settings = true;
    ram_bond_count = 0; /* nothing was loaded from flash */
    CHECK(register_pairing_policy() == 0);
    safe_recovery_enrollment();
    CHECK(transport_pairing_window_open());
    now_ms += PAIRING_WINDOW_NORMAL_MS; /* the recovery window is longer */
    CHECK(transport_pairing_window_open());
    pair(&phone_b, true);
    CHECK(protected_open(&phone_b) && !disconnect_requested && !transport_pairing_window_open());
    ram_settings = false;
    CHECK(stored_keys_count() == 1 && marker() == BOND_POLICY_DONE); /* flash untouched */

    /* A charger hold whose settings did not fall back opens nothing: no
     * durable enrollment in SAFE. */
    reboot();
    manual_entry = true;
    CHECK(register_pairing_policy() == 0);
    safe_recovery_enrollment();
    CHECK(!transport_pairing_window_open());

    /* RAM settings without the hold open nothing. */
    reboot();
    fallback = true;
    ram_settings = true;
    ram_bond_count = 0;
    CHECK(register_pairing_policy() == 0);
    safe_recovery_enrollment();
    CHECK(!transport_pairing_window_open());

    /* Back in normal mode the stored owner bond is still the owner. */
    CHECK(boot_normal() && ram_bond_count == 1);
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
    if (failures) {
        printf("%d bond policy checks failed\n", failures);
        return 1;
    }
    puts("all bond policy checks passed");
    return 0;
}
