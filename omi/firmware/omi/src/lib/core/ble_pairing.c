#include "ble_pairing.h"

#include <errno.h>
#include <string.h>
#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/conn.h>
#include <zephyr/bluetooth/hci.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/settings/settings.h>

#include "ble_open_mode.h"
#include "pairing_window.h"

LOG_MODULE_REGISTER(ble_pairing, CONFIG_LOG_DEFAULT_LEVEL);

#define FULL_SIGNAL_MS 3000

static pairing_window_t window;
static struct k_spinlock lock;
static bool clear_failed;
static int64_t full_signal_until;

/* ------------------------------------------------------------------------- */
/* Bond counting                                                             */

static void count_bond(const struct bt_bond_info *info, void *user_data)
{
    ARG_UNUSED(info);
    ++*(uint32_t *) user_data;
}

static uint32_t bonds_in_host(void)
{
    uint32_t count = 0;
    bt_foreach_bond(BT_ID_DEFAULT, count_bond, &count);
    return count;
}

struct peer_match {
    const bt_addr_le_t *peer;
    bool found;
};

static void match_bond(const struct bt_bond_info *info, void *user_data)
{
    struct peer_match *match = user_data;
    if (bt_addr_le_eq(&info->addr, match->peer)) {
        match->found = true;
    }
}

/* The host resolves a bonded peer's private address to its identity address
 * when the link is created, so the destination matches the stored bond. */
static bool peer_has_bond(struct bt_conn *conn)
{
    struct peer_match match = {.peer = bt_conn_get_dst(conn), .found = false};
    bt_foreach_bond(BT_ID_DEFAULT, match_bond, &match);
    return match.found;
}

/* ------------------------------------------------------------------------- */
/* Verified bond clear                                                       */

#define BOND_CLEAR_SUBTREE "omibond"
#define BOND_CLEAR_KEY BOND_CLEAR_SUBTREE "/clear"
#define BOND_CLEAR_PENDING 1U
#define BOND_CLEAR_DONE 2U
#define BOND_RESET_PENDING 3U
static int64_t add_requested_at = -1;

#define STORED_KEYS_SUBTREE "bt/keys"
#define STORED_KEY_NAMES 8
#define STORED_KEY_NAME_LEN 32

struct marker_read {
    bool found;
    uint8_t value;
    int err;
};

static int marker_visit(const char *key, size_t len, settings_read_cb read_cb, void *cb_arg, void *param)
{
    struct marker_read *m = param;
    if (key == NULL || strcmp(key, "clear") != 0) {
        return 0;
    }
    m->found = true;
    if (len != sizeof(m->value)) {
        m->err = -EBADMSG;
        return 0;
    }
    ssize_t rc = read_cb(cb_arg, &m->value, sizeof(m->value));
    m->err = rc == (ssize_t) sizeof(m->value) ? 0 : (rc < 0 ? (int) rc : -EIO);
    return 0;
}

/* true only when the marker reads back DONE. */
static int marker_state(void)
{
    struct marker_read m = {0};
    int err = settings_load_subtree_direct(BOND_CLEAR_SUBTREE, marker_visit, &m);
    if (err || m.err)
        return err ? err : m.err;
    return m.found ? (m.value ? m.value : -EBADMSG) : 0;
}

static int marker_write(uint8_t value)
{
    return settings_save_one(BOND_CLEAR_KEY, &value, sizeof(value));
}

struct stored_keys {
    int count;
    char names[STORED_KEY_NAMES][STORED_KEY_NAME_LEN];
};

static int stored_keys_visit(const char *key, size_t len, settings_read_cb read_cb, void *cb_arg, void *param)
{
    ARG_UNUSED(len);
    ARG_UNUSED(read_cb);
    ARG_UNUSED(cb_arg);
    struct stored_keys *found = param;
    if (key == NULL) {
        return 0;
    }
    if (found->count < STORED_KEY_NAMES && strlen(key) < STORED_KEY_NAME_LEN) {
        strcpy(found->names[found->count], key);
    }
    found->count++;
    return 0;
}

/* Bonds in flash, not the host's RAM table: the host drops key-delete errors
 * and never deletes a key it did not load. */
static int stored_bond_count(struct stored_keys *found)
{
    struct stored_keys local;
    struct stored_keys *keys = found != NULL ? found : &local;
    memset(keys, 0, sizeof(*keys));
    int err = settings_load_subtree_direct(STORED_KEYS_SUBTREE, stored_keys_visit, keys);
    return err < 0 ? err : keys->count;
}

static void disconnect_link(struct bt_conn *conn, void *data)
{
    ARG_UNUSED(data);
    (void) bt_conn_disconnect(conn, BT_HCI_ERR_REMOTE_USER_TERM_CONN);
}

/* Remove every bond from the host and from flash, and prove it. */
static int clear_bonds_verified(void)
{
    (void) bt_unpair(BT_ID_DEFAULT, BT_ADDR_LE_ANY);
    if (bonds_in_host() != 0U) {
        return -EIO;
    }
    struct stored_keys found;
    int count = stored_bond_count(&found);
    if (count < 0) {
        return count;
    }
    for (int i = 0; i < count && i < STORED_KEY_NAMES; i++) {
        char name[sizeof(STORED_KEYS_SUBTREE) + STORED_KEY_NAME_LEN + 1];
        snprintf(name, sizeof(name), STORED_KEYS_SUBTREE "/%s", found.names[i]);
        int err = settings_delete(name);
        if (err) {
            LOG_WRN("Deleting stored bond %s failed (err %d)", name, err);
        }
    }
    count = stored_bond_count(NULL);
    if (count != 0) {
        LOG_ERR("A stored bond survived the clear, or the store is unreadable (%d)", count);
        return count < 0 ? count : -EIO;
    }
    return 0;
}

static void set_ready(bool ready, bool failed)
{
    k_spinlock_key_t key = k_spin_lock(&lock);
    pairing_window_set_ready(&window, ready);
    if (!ready)
        add_requested_at = -1;
    clear_failed = failed;
    k_spin_unlock(&lock, key);
}

/* PENDING is written before the deletion and DONE only after it is proven.
 * Until DONE reads back, every boot repeats the clear right after the bonds
 * load and before advertising starts, so a key that survived a failed
 * deletion is never usable. */
static bool run_bond_clear(uint8_t pending)
{
    set_ready(false, false);
    int err = marker_write(pending);
    if (err) {
        set_ready(false, true);
        return false;
    }
    err = ble_open_mode_disable();
    if (!err) {
        err = clear_bonds_verified();
    }
    if (!err) {
        err = marker_write(BOND_CLEAR_DONE);
    }
    bool proven = !err && marker_state() == BOND_CLEAR_DONE;
    set_ready(proven, !proven);
    if (!proven) {
        LOG_ERR("Bond clear not proven (err %d); it is retried at the next boot", err);
    } else {
        LOG_INF("All bonds cleared and verified");
    }
    return proven;
}

/* ------------------------------------------------------------------------- */
/* Pairing window                                                            */

static bool open_window(pairing_window_kind_t kind, uint32_t duration_ms)
{
    k_spinlock_key_t key = k_spin_lock(&lock);
    bool opened = pairing_window_open(&window, k_uptime_get(), kind, duration_ms);
    k_spin_unlock(&lock, key);
    if (opened) {
        LOG_INF("Pairing window (%d) open for %u s", (int) kind, duration_ms / 1000U);
    } else {
        LOG_WRN("Pairing window not opened");
    }
    return opened;
}

static bool window_displaces(struct bt_conn *conn)
{
    bool bonded = peer_has_bond(conn);
    k_spinlock_key_t key = k_spin_lock(&lock);
    bool displace = pairing_window_displaces(&window, k_uptime_get(), bonded);
    k_spin_unlock(&lock, key);
    return displace;
}

static void displace_bonded(struct bt_conn *conn, void *data)
{
    ARG_UNUSED(data);
    if (window_displaces(conn)) {
        LOG_INF("Add-device window: dropping a bonded link to free the slot");
        (void) bt_conn_disconnect(conn, BT_HCI_ERR_REMOTE_USER_TERM_CONN);
    }
}

bool ble_pairing_window_open(void)
{
    k_spinlock_key_t key = k_spin_lock(&lock);
    bool open = pairing_window_is_open(&window, k_uptime_get());
    k_spin_unlock(&lock, key);
    return open;
}

bool ble_pairing_clear_failed(void)
{
    k_spinlock_key_t key = k_spin_lock(&lock);
    bool failed = clear_failed || k_uptime_get() < full_signal_until;
    k_spin_unlock(&lock, key);
    return failed;
}

bool ble_link_secure(struct bt_conn *conn)
{
    if (conn == NULL) {
        return false;
    }
#if defined(CONFIG_OMI_REQUIRE_BLE_ENCRYPTION)
    k_spinlock_key_t key = k_spin_lock(&lock);
    bool ready = window.enrollment_ready;
    k_spin_unlock(&lock, key);
    return ready && bt_conn_get_security(conn) >= BT_SECURITY_L2 && peer_has_bond(conn);
#else
    return true;
#endif
}

/* ------------------------------------------------------------------------- */
/* Gestures                                                                  */

static void reset_work_handler(struct k_work *work)
{
    ARG_UNUSED(work);
    set_ready(false, false);
    /* The old owner's link must not survive the reset. */
    bt_conn_foreach(BT_CONN_TYPE_LE, disconnect_link, NULL);
    if (!run_bond_clear(BOND_RESET_PENDING)) {
        return;
    }
    open_window(PAIRING_WINDOW_RESET, PAIRING_WINDOW_NORMAL_MS);
}
static K_WORK_DEFINE(reset_work, reset_work_handler);

void ble_pairing_reset(void)
{
    k_work_submit(&reset_work);
}

int ble_pairing_request_add(struct bt_conn *conn)
{
    if (!ble_link_secure(conn))
        return -EACCES;
    if (bonds_in_host() >= CONFIG_BT_MAX_PAIRED)
        return -ENOSPC;
    k_spinlock_key_t key = k_spin_lock(&lock);
    bool ready = window.enrollment_ready;
    if (ready)
        add_requested_at = k_uptime_get();
    k_spin_unlock(&lock, key);
    return ready ? 0 : -EAGAIN;
}

bool ble_pairing_single_tap(int64_t press_ms)
{
    k_spinlock_key_t key = k_spin_lock(&lock);
    bool add = pairing_consume_add(&add_requested_at, press_ms, k_uptime_get());
    k_spin_unlock(&lock, key);
    if (add) {
        ble_open_mode_cancel_request();
        ble_pairing_add_device();
        return true;
    }
    if (ble_open_mode_confirm(press_ms))
        return true;
    if (bonds_in_host() == 0U) {
        open_window(PAIRING_WINDOW_FIRST_SETUP, PAIRING_WINDOW_NORMAL_MS);
    }
    return false;
}

void ble_pairing_add_device(void)
{
    if (bonds_in_host() >= CONFIG_BT_MAX_PAIRED) {
        LOG_WRN("Add device: the bond table is full; reset to remove devices");
        k_spinlock_key_t key = k_spin_lock(&lock);
        full_signal_until = k_uptime_get() + FULL_SIGNAL_MS;
        k_spin_unlock(&lock, key);
        return;
    }
    if (open_window(PAIRING_WINDOW_ADD_DEVICE, PAIRING_WINDOW_NORMAL_MS)) {
        bt_conn_foreach(BT_CONN_TYPE_LE, displace_bonded, NULL);
    }
}

/* ------------------------------------------------------------------------- */
/* Host callbacks                                                            */

static enum bt_security_err pairing_accept(struct bt_conn *conn, const struct bt_conn_pairing_feat *const feat)
{
    bool bonded = peer_has_bond(conn);
    uint32_t stored = bonds_in_host();
    k_spinlock_key_t key = k_spin_lock(&lock);
    pairing_admit_t admit =
        pairing_window_admits(&window, k_uptime_get(), feat->auth_req, stored, CONFIG_BT_MAX_PAIRED, bonded);
    k_spin_unlock(&lock, key);
    if (admit != PAIRING_ADMIT) {
        LOG_INF("Pairing refused (%d)", (int) admit);
        return BT_SECURITY_ERR_PAIR_NOT_ALLOWED;
    }
    return BT_SECURITY_ERR_SUCCESS;
}

/* No interactive callbacks: IO capability stays NoInputNoOutput (Just Works). */
static struct bt_conn_auth_cb auth_callbacks = {
    .pairing_accept = pairing_accept,
};

static void pairing_complete(struct bt_conn *conn, bool bonded)
{
    if (!bonded) {
        /* BT_BONDING_REQUIRED should make this unreachable. */
        LOG_ERR("Pairing completed without a bond; dropping the link");
        (void) bt_unpair(BT_ID_DEFAULT, bt_conn_get_dst(conn));
        (void) bt_conn_disconnect(conn, BT_HCI_ERR_AUTH_FAIL);
        return;
    }
    k_spinlock_key_t key = k_spin_lock(&lock);
    pairing_window_bonded(&window);
    k_spin_unlock(&lock, key);
    LOG_INF("New bond made; pairing window closed");
}

static void pairing_failed(struct bt_conn *conn, enum bt_security_err reason)
{
    ARG_UNUSED(conn);
    LOG_WRN("Pairing failed (reason %d)", (int) reason);
}

static struct bt_conn_auth_info_cb auth_info_callbacks = {
    .pairing_complete = pairing_complete,
    .pairing_failed = pairing_failed,
};

static void policy_connected(struct bt_conn *conn, uint8_t err)
{
    k_spinlock_key_t key = k_spin_lock(&lock);
    bool ready = window.enrollment_ready;
    k_spin_unlock(&lock, key);
    if (!err && (!ready || window_displaces(conn))) {
        LOG_INF("Add-device window: dropping a bonded central to free the slot");
        (void) bt_conn_disconnect(conn, BT_HCI_ERR_REMOTE_USER_TERM_CONN);
    }
}

static struct bt_conn_cb policy_conn_callbacks = {
    .connected = policy_connected,
};

static int register_callbacks(void)
{
    /* Replace whatever was registered before: tolerating -EALREADY would leave
     * pairing_accept uninstalled and every pairing admitted. */
    (void) bt_conn_auth_cb_register(NULL);
    int err = bt_conn_auth_cb_register(&auth_callbacks);
    if (err) {
        return err;
    }
    err = bt_conn_auth_info_cb_register(&auth_info_callbacks);
    if (err && err != -EALREADY) {
        return err;
    }
    err = bt_conn_cb_register(&policy_conn_callbacks);
    return err == -EEXIST ? 0 : err;
}

int ble_pairing_start(void)
{
    int err = register_callbacks();
    if (err) {
        LOG_ERR("Pairing policy registration failed (err %d)", err);
        return err;
    }
    /* Firmware before this policy did not keep bonds, except 3.0.18, so a
     * stored key may belong to a phone that forgot it long ago. The first
     * boot clears every bond once; a reset that did not finish is retried. */
    int marker = marker_state();
    if (marker == BOND_CLEAR_DONE) {
        set_ready(true, false);
    } else {
        if (marker != 0 && marker != BOND_CLEAR_PENDING && marker != BOND_RESET_PENDING)
            return -EIO;
        bool migration = marker != BOND_RESET_PENDING;
        if (!run_bond_clear(migration ? BOND_CLEAR_PENDING : BOND_RESET_PENDING))
            return -EIO;
        if (migration)
            open_window(PAIRING_WINDOW_FIRST_SETUP, PAIRING_WINDOW_NORMAL_MS);
    }
    return 0;
}

int ble_pairing_start_safe(bool entered_by_hold)
{
    int err = register_callbacks();
    if (err) {
        LOG_ERR("Pairing policy registration failed (err %d)", err);
        return err;
    }
    set_ready(true, false);
    if (entered_by_hold) {
        open_window(PAIRING_WINDOW_RECOVERY, PAIRING_WINDOW_RECOVERY_MS);
    }
    return 0;
}
