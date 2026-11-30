/* Host test for the pairing policy in src/lib/core/transport.c: bond
 * migration, durable clear, the physical pairing windows and SAFE recovery.
 * run_ble_policy_tests.sh extracts the "Pairing policy" block verbatim into
 * pairing_policy.inc; this file supplies the host and settings it calls, with
 * failure injection for interrupted writes, lost deletes and reboots. */
#include <errno.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>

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
#define snprintk snprintf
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

/* Settings: a small key/value store with failure injection. */
typedef ssize_t (*settings_read_cb)(void *cb_arg, void *data, size_t len);
typedef int (
    *settings_load_direct_cb)(const char *key, size_t len, settings_read_cb read_cb, void *cb_arg, void *param);
struct entry {
    bool used;
    char name[48];
    uint8_t value[8];
    size_t len;
};
#define STORE_SIZE 12
static struct entry store[STORE_SIZE];
static int load_error;          /* the backend cannot be read */
static ssize_t read_error;      /* reading a value fails */
static int save_error;          /* a write is refused */
static bool lose_saves;         /* a write reports success but never lands */
static int named_delete_errors; /* settings_delete() fails this many times */

static struct entry *find_entry(const char *name)
{
    for (int i = 0; i < STORE_SIZE; i++) {
        if (store[i].used && strcmp(store[i].name, name) == 0) {
            return &store[i];
        }
    }
    return NULL;
}

static void put_entry(const char *name, const void *value, size_t len)
{
    struct entry *e = find_entry(name);
    for (int i = 0; e == NULL && i < STORE_SIZE; i++) {
        if (!store[i].used) {
            e = &store[i];
        }
    }
    if (e == NULL || len > sizeof(e->value)) {
        abort();
    }
    e->used = true;
    snprintf(e->name, sizeof(e->name), "%s", name);
    memcpy(e->value, value, len);
    e->len = len;
}

static ssize_t entry_read(void *cb_arg, void *data, size_t len)
{
    struct entry *e = cb_arg;
    if (read_error) {
        return read_error;
    }
    size_t n = len < e->len ? len : e->len;
    memcpy(data, e->value, n);
    return (ssize_t) n;
}

static int settings_load_subtree_direct(const char *subtree, settings_load_direct_cb cb, void *param)
{
    if (load_error) {
        return load_error;
    }
    size_t n = strlen(subtree);
    for (int i = 0; i < STORE_SIZE; i++) {
        struct entry *e = &store[i];
        if (e->used && strncmp(e->name, subtree, n) == 0 && (e->name[n] == '\0' || e->name[n] == '/')) {
            /* Zephyr passes NULL for the exact key, the remainder otherwise. */
            cb(e->name[n] == '\0' ? NULL : e->name + n + 1, e->len, entry_read, e, param);
        }
    }
    return 0;
}

static int settings_save_one(const char *name, const void *value, size_t len)
{
    if (save_error) {
        return save_error;
    }
    if (!lose_saves) {
        put_entry(name, value, len);
    }
    return 0;
}

static int settings_delete(const char *name)
{
    if (named_delete_errors > 0) {
        named_delete_errors--;
        return -EIO;
    }
    struct entry *e = find_entry(name);
    if (e != NULL) {
        e->used = false;
    }
    return 0;
}

static int stored_keys(void)
{
    int count = 0;
    for (int i = 0; i < STORE_SIZE; i++) {
        count += store[i].used && strncmp(store[i].name, "bt/keys/", 8) == 0;
    }
    return count;
}

static int marker(void)
{
    struct entry *e = find_entry("omibond/policy");
    return e == NULL ? -1 : (e->len == 1 ? e->value[0] : -2);
}

/* Host bond table: RAM keys, deleted from flash by bt_unpair() unless the
 * delete is lost (the pinned host drops key-delete errors). */
typedef struct {
    uint8_t type;
    uint8_t a[6];
} bt_addr_le_t;
#define BT_ID_DEFAULT 0
static int ram_bonds;
static bool unpair_loses_delete;

static int bt_unpair(uint8_t id, const bt_addr_le_t *addr)
{
    (void) id;
    (void) addr;
    ram_bonds = 0;
    for (int i = 0; !unpair_loses_delete && i < STORE_SIZE; i++) {
        if (store[i].used && strncmp(store[i].name, "bt/keys/", 8) == 0) {
            store[i].used = false;
        }
    }
    return 0;
}

static bool transport_has_bond(void)
{
    return ram_bonds > 0;
}

/* A bond the host made and, unless lost, wrote to flash. */
static void make_bond(const char *suffix, bool reaches_flash)
{
    char name[48];
    snprintf(name, sizeof(name), "bt/keys/%s", suffix);
    if (reaches_flash) {
        put_entry(name, "k", 1);
    }
    ram_bonds++;
}

/* Connections. */
struct bt_conn {
    int refs;
};
static struct bt_conn phone;
static struct bt_conn *current;
static int retire_after = -1; /* polls before a requested disconnect lands; -1 never */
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

static const bt_addr_le_t peer_addr;
static const bt_addr_le_t *bt_conn_get_dst(const struct bt_conn *conn)
{
    (void) conn;
    return &peer_addr;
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

/* SMP callbacks. */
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
static const struct bt_conn_auth_cb *auth_cb;
static struct bt_conn_auth_info_cb *info_cb;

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

static enum bt_security_err admit_everything(struct bt_conn *conn, const struct bt_conn_pairing_feat *const feat)
{
    (void) conn;
    (void) feat;
    return BT_SECURITY_ERR_SUCCESS;
}

static int bt_conn_auth_info_cb_register(struct bt_conn_auth_info_cb *cb)
{
    if (info_cb != NULL) {
        return -EALREADY;
    }
    info_cb = cb;
    return 0;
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

/* Power cycle: RAM state is gone and the host reloads the bonds in flash. */
static void reboot(void)
{
    pairing_window = (pairing_window_t){0};
    bond_check_conn = NULL;
    bond_check_work.pending = false;
    auth_cb = NULL;
    info_cb = NULL;
    ram_bonds = stored_keys();
    current = NULL;
    disconnect_requested = false;
    retire_after = -1;
    retire_polls = 0;
    load_error = 0;
    read_error = 0;
    save_error = 0;
    lose_saves = false;
    named_delete_errors = 0;
    unpair_loses_delete = false;
    manual_entry = false;
    fallback = false;
    now_ms += 1000;
}

static void factory(void)
{
    memset(store, 0, sizeof(store));
    reboot();
}

/* transport_start(): register the policy, then enroll only after migration. */
static bool boot_normal(void)
{
    reboot();
    CHECK(register_pairing_policy() == 0);
    set_enrollment_ready(complete_bond_migration());
    return enrollment_ready();
}

static enum bt_security_err pair_request(uint8_t auth_req)
{
    struct bt_conn_pairing_feat feat = {.auth_req = auth_req};
    return auth_cb->pairing_accept(&phone, &feat);
}

/* A phone pairs; the host reports completion and the policy checks flash. */
static void pairing_finishes(bool reaches_flash)
{
    make_bond("aabbccddeeff0", reaches_flash);
    current = &phone;
    info_cb->pairing_complete(&phone, true);
    run_work(&bond_check_work);
}

static void test_fresh_device(void)
{
    factory();
    CHECK(boot_normal());
    CHECK(marker() == BOND_POLICY_DONE);
    /* Ready is not open: nobody can pair until the pendant is touched. */
    CHECK(!transport_pairing_window_open());
    CHECK(pair_request(PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_PAIR_NOT_ALLOWED);
    CHECK(transport_tap_opens_pairing());
    CHECK(pair_request(0) == BT_SECURITY_ERR_PAIR_NOT_ALLOWED); /* no bond, no pairing */
    CHECK(pair_request(PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_SUCCESS);
    pairing_finishes(true);
    CHECK(!transport_pairing_window_open() && stored_keys() == 1 && !disconnect_requested);
    /* The bond survives every later boot and the window stays shut. */
    for (int i = 0; i < 3; i++) {
        CHECK(boot_normal() && ram_bonds == 1 && stored_keys() == 1 && !transport_pairing_window_open());
    }
    CHECK(!transport_tap_opens_pairing()); /* bonded: a tap is only a tap */
    CHECK(pair_request(PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_PAIR_NOT_ALLOWED);
}

static void test_window_expires_and_tap_asks_connected_phone(void)
{
    factory();
    CHECK(boot_normal());
    current = &phone;
    int requests = security_requests;
    CHECK(transport_tap_opens_pairing());
    CHECK(security_requests == requests + 1 && phone.refs == 0);
    now_ms += PAIRING_WINDOW_NORMAL_MS;
    CHECK(!transport_pairing_window_open());
    CHECK(pair_request(PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_PAIR_NOT_ALLOWED);
}

static void test_migration_from_persisted_bond(void)
{
    factory();
    make_bond("112233445566", true); /* 3.0.18 persisted keys */
    CHECK(boot_normal());
    CHECK(stored_keys() == 0 && ram_bonds == 0 && marker() == BOND_POLICY_DONE);
}

static void test_migration_interrupted_before_delete(void)
{
    factory();
    make_bond("112233445566", true);
    /* The host loses the key delete and the by-name delete fails: PENDING
     * stays, enrollment stays closed, and the next boot finishes the job. */
    reboot();
    CHECK(register_pairing_policy() == 0);
    unpair_loses_delete = true;
    named_delete_errors = 5;
    set_enrollment_ready(complete_bond_migration());
    CHECK(!enrollment_ready() && marker() == BOND_POLICY_PENDING && stored_keys() == 1);
    CHECK(!transport_tap_opens_pairing());
    CHECK(boot_normal());
    CHECK(stored_keys() == 0 && marker() == BOND_POLICY_DONE);
}

static void test_migration_lost_host_delete_is_repaired(void)
{
    factory();
    make_bond("112233445566", true);
    reboot();
    CHECK(register_pairing_policy() == 0);
    unpair_loses_delete = true; /* bt_unpair() "succeeds" but the key stays in flash */
    set_enrollment_ready(complete_bond_migration());
    CHECK(enrollment_ready() && stored_keys() == 0 && marker() == BOND_POLICY_DONE);
}

static void test_migration_done_write_fails(void)
{
    factory();
    reboot();
    CHECK(register_pairing_policy() == 0);
    CHECK(settings_save_one("omibond/policy", &(uint8_t){BOND_POLICY_PENDING}, 1) == 0);
    lose_saves = true; /* DONE never lands */
    set_enrollment_ready(complete_bond_migration());
    CHECK(!enrollment_ready() && marker() == BOND_POLICY_PENDING);
    CHECK(!transport_tap_opens_pairing());
    CHECK(boot_normal() && marker() == BOND_POLICY_DONE);
}

static void test_marker_start_write_fails(void)
{
    factory();
    make_bond("112233445566", true);
    reboot();
    CHECK(register_pairing_policy() == 0);
    save_error = -ENOSPC;
    set_enrollment_ready(complete_bond_migration());
    /* Nothing is cleared before PENDING is durable. */
    CHECK(!enrollment_ready() && marker() == -1 && stored_keys() == 1);
}

static void test_unreadable_marker_keeps_owner_bond(void)
{
    factory();
    CHECK(boot_normal());
    CHECK(transport_tap_opens_pairing());
    CHECK(pair_request(PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_SUCCESS);
    pairing_finishes(true);
    CHECK(stored_keys() == 1);

    /* A transient read failure is not "absent": the owner's bond stays. */
    reboot();
    CHECK(register_pairing_policy() == 0);
    read_error = -EIO;
    set_enrollment_ready(complete_bond_migration());
    CHECK(!enrollment_ready() && stored_keys() == 1 && ram_bonds == 1);

    reboot();
    CHECK(register_pairing_policy() == 0);
    load_error = -EIO;
    set_enrollment_ready(complete_bond_migration());
    CHECK(!enrollment_ready() && stored_keys() == 1);

    /* Corrupt values: wrong length, unknown value. */
    put_entry("omibond/policy", "\x02\x02", 2);
    CHECK(!boot_normal() && stored_keys() == 1);
    put_entry("omibond/policy", "\x07", 1);
    CHECK(!boot_normal() && stored_keys() == 1);
    CHECK(transport_clear_bonds() == -EIO && stored_keys() == 1);

    put_entry("omibond/policy", "\x02", 1);
    CHECK(boot_normal() && stored_keys() == 1 && ram_bonds == 1);
}

static void test_bond_that_misses_flash_is_dropped(void)
{
    factory();
    CHECK(boot_normal());
    CHECK(transport_tap_opens_pairing());
    CHECK(pair_request(PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_SUCCESS);
    pairing_finishes(false);
    CHECK(disconnect_requested && disconnect_reason == BT_HCI_ERR_AUTH_FAIL && ram_bonds == 0);
    CHECK(transport_pairing_window_open()); /* the phone may retry */
    CHECK(phone.refs == 0);
}

static void test_manual_clear(void)
{
    factory();
    CHECK(boot_normal());
    CHECK(transport_tap_opens_pairing());
    pairing_finishes(true);
    disconnect_requested = false;

    /* A link that never retires keeps the bond and opens nothing. */
    current = &phone;
    retire_after = -1;
    CHECK(transport_clear_bonds() == -ETIMEDOUT);
    CHECK(stored_keys() == 1 && ram_bonds == 1 && !transport_pairing_window_open());
    CHECK(phone.refs == 0);

    /* A delete that cannot be proven reports failure and opens nothing. */
    disconnect_requested = false;
    current = NULL;
    unpair_loses_delete = true;
    named_delete_errors = 5;
    CHECK(transport_clear_bonds() == -EIO);
    CHECK(stored_keys() == 1 && !transport_pairing_window_open());

    /* The exact reset: link retired, deletion durable, then the window. */
    unpair_loses_delete = false;
    named_delete_errors = 0;
    ram_bonds = stored_keys();
    current = &phone;
    disconnect_requested = false;
    retire_after = 3;
    retire_polls = 0;
    CHECK(transport_clear_bonds() == 0);
    CHECK(disconnect_reason == BT_HCI_ERR_REMOTE_USER_TERM_CONN && current == NULL);
    CHECK(stored_keys() == 0 && ram_bonds == 0 && transport_pairing_window_open());
    CHECK(phone.refs == 0);

    /* Phone B enrolls, survives a reboot, and phone A cannot take it back. */
    CHECK(pair_request(PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_SUCCESS);
    pairing_finishes(true);
    CHECK(boot_normal() && stored_keys() == 1 && !transport_pairing_window_open());
    CHECK(pair_request(PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_PAIR_NOT_ALLOWED);
}

static void test_safe_recovery(void)
{
    factory();
    CHECK(boot_normal());
    CHECK(transport_tap_opens_pairing());
    pairing_finishes(true);

    /* Crash-loop SAFE, or a latch kept across a reset: bond kept, no window. */
    reboot();
    CHECK(register_pairing_policy() == 0);
    safe_recovery_enrollment();
    CHECK(!enrollment_ready() && !transport_pairing_window_open() && stored_keys() == 1);
    CHECK(pair_request(PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_PAIR_NOT_ALLOWED);

    /* Charger hold on this boot: lost phone, one new phone may enroll. */
    reboot();
    CHECK(register_pairing_policy() == 0);
    manual_entry = true;
    safe_recovery_enrollment();
    CHECK(stored_keys() == 0 && transport_pairing_window_open() && marker() == BOND_POLICY_DONE);
    now_ms += PAIRING_WINDOW_NORMAL_MS; /* the recovery window is longer */
    CHECK(transport_pairing_window_open());
    CHECK(pair_request(PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_SUCCESS);
    pairing_finishes(true);
    CHECK(!transport_pairing_window_open() && stored_keys() == 1);

    /* A watchdog reset keeps the SAFE latch but not the hold: the phone that
     * just enrolled keeps its bond. */
    reboot();
    CHECK(register_pairing_policy() == 0);
    safe_recovery_enrollment();
    CHECK(stored_keys() == 1 && !transport_pairing_window_open());

    /* Back in normal mode the recovered phone is the owner. */
    CHECK(boot_normal() && ram_bonds == 1 && !transport_pairing_window_open());
}

static void test_safe_recovery_on_ram_settings(void)
{
    factory();
    reboot();
    fallback = true; /* settings backend failed: RAM keys only */
    manual_entry = true;
    CHECK(register_pairing_policy() == 0);
    safe_recovery_enrollment();
    CHECK(transport_pairing_window_open() && marker() == -1);
    CHECK(pair_request(PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_SUCCESS);
    pairing_finishes(false); /* nothing reaches flash, the session keeps the key */
    CHECK(!disconnect_requested && ram_bonds == 1 && !transport_pairing_window_open());

    /* Without the hold, RAM settings open nothing. */
    reboot();
    fallback = true;
    CHECK(register_pairing_policy() == 0);
    safe_recovery_enrollment();
    CHECK(!transport_pairing_window_open());
}

static void test_register_is_idempotent(void)
{
    factory();
    reboot();
    CHECK(register_pairing_policy() == 0);
    CHECK(register_pairing_policy() == 0);
    CHECK(auth_cb == &pairing_auth_callbacks);
}

static void test_policy_replaces_earlier_auth_callbacks(void)
{
    static const struct bt_conn_auth_cb other = {.pairing_accept = admit_everything};
    factory();
    reboot();
    CHECK(bt_conn_auth_cb_register(&other) == 0);
    CHECK(register_pairing_policy() == 0);
    CHECK(auth_cb == &pairing_auth_callbacks);
    set_enrollment_ready(complete_bond_migration());
    CHECK(pair_request(PAIRING_AUTH_REQ_BONDING) == BT_SECURITY_ERR_PAIR_NOT_ALLOWED);
}

int main(void)
{
    test_fresh_device();
    test_window_expires_and_tap_asks_connected_phone();
    test_migration_from_persisted_bond();
    test_migration_interrupted_before_delete();
    test_migration_lost_host_delete_is_repaired();
    test_migration_done_write_fails();
    test_marker_start_write_fails();
    test_unreadable_marker_keeps_owner_bond();
    test_bond_that_misses_flash_is_dropped();
    test_manual_clear();
    test_safe_recovery();
    test_safe_recovery_on_ram_settings();
    test_register_is_idempotent();
    test_policy_replaces_earlier_auth_callbacks();
    if (failures) {
        printf("%d bond policy checks failed\n", failures);
        return 1;
    }
    puts("all bond policy checks passed");
    return 0;
}
