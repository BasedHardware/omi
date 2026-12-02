#include "ble_open_mode.h"
#ifdef CONFIG_OMI_BLE_OPEN_MODE
#include <errno.h>
#include <zephyr/settings/settings.h>

#include "ble_pairing.h"
#include "config.h"
#include "open_consent.h"
#include "transport.h"
#define DEV_UUID(id) BT_UUID_DECLARE_128(BT_UUID_128_ENCODE(id, 0xE8F2, 0x537E, 0x4F6C, 0xD104768A1214))
#define SWITCH_KEY "omidev/enabled"
static K_MUTEX_DEFINE(control_lock);
static atomic_t enabled;
static struct bt_conn *requester;
static int64_t requested_at;
static void cancel_request(void)
{
    if (requester) {
        bt_conn_unref(requester);
        requester = NULL;
    }
}
void ble_open_mode_cancel_request(void)
{
    k_mutex_lock(&control_lock, K_FOREVER);
    cancel_request();
    k_mutex_unlock(&control_lock);
}
static int save_mode(uint8_t value)
{
    int err = settings_save_one(SWITCH_KEY, &value, sizeof(value));
    if (!err || !value) {
        atomic_set(&enabled, value);
    }
    return err;
}
int ble_open_mode_disable(void)
{
    k_mutex_lock(&control_lock, K_FOREVER);
    cancel_request();
    int err = save_mode(0);
    k_mutex_unlock(&control_lock);
    return err;
}
bool ble_open_mode_confirm(int64_t press_ms)
{
    k_mutex_lock(&control_lock, K_FOREVER);
    struct bt_conn *conn = get_current_connection_ref();
    bool accept =
        open_consent_valid(conn && conn == requester, ble_link_secure(conn), press_ms, k_uptime_get(), requested_at);
    if (accept) {
        accept = save_mode(1) == 0;
    }
    cancel_request();
    if (conn)
        bt_conn_unref(conn);
    k_mutex_unlock(&control_lock);
    return accept;
}
bool ble_open_mode_enabled(void)
{
    return atomic_get(&enabled);
}
static ssize_t set_mode(struct bt_conn *conn,
                        const struct bt_gatt_attr *attr,
                        const void *buf,
                        uint16_t len,
                        uint16_t off,
                        uint8_t flags)
{
    if (!ble_link_secure(conn))
        return BT_GATT_ERR(BT_ATT_ERR_AUTHORIZATION);
    if (off || len != 1 || *(const uint8_t *) buf > 1)
        return BT_GATT_ERR(BT_ATT_ERR_VALUE_NOT_ALLOWED);
    if (!*(const uint8_t *) buf)
        return ble_open_mode_disable() ? BT_GATT_ERR(BT_ATT_ERR_UNLIKELY) : len;
    k_mutex_lock(&control_lock, K_FOREVER);
    cancel_request();
    requester = bt_conn_ref(conn);
    requested_at = k_uptime_get();
    k_mutex_unlock(&control_lock);
    return len;
}
static ssize_t codec(struct bt_conn *conn, const struct bt_gatt_attr *attr, void *buf, uint16_t len, uint16_t off)
{
    if (!ble_open_mode_enabled())
        return BT_GATT_ERR(BT_ATT_ERR_AUTHORIZATION);
    uint8_t id = CODEC_ID;
    return bt_gatt_attr_read(conn, attr, buf, len, off, &id, sizeof(id));
}
static struct bt_gatt_attr attrs[] = {
    BT_GATT_PRIMARY_SERVICE(DEV_UUID(0x19B1D000)),
    BT_GATT_CHARACTERISTIC(DEV_UUID(0x19B1D001), BT_GATT_CHRC_WRITE, BT_GATT_PERM_WRITE_ENCRYPT, NULL, set_mode, NULL),
    BT_GATT_CHARACTERISTIC(DEV_UUID(0x19B1D002), BT_GATT_CHRC_READ, BT_GATT_PERM_READ, codec, NULL, NULL),
    BT_GATT_CHARACTERISTIC(DEV_UUID(0x19B1D003), BT_GATT_CHRC_NOTIFY, BT_GATT_PERM_NONE, NULL, NULL, NULL),
    BT_GATT_CCC(NULL, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),
    BT_GATT_CHARACTERISTIC(DEV_UUID(0x19B1D004), BT_GATT_CHRC_NOTIFY, BT_GATT_PERM_NONE, NULL, NULL, NULL),
    BT_GATT_CCC(NULL, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),
};
static struct bt_gatt_service service = BT_GATT_SERVICE(attrs);
const struct bt_gatt_attr *ble_dev_audio(struct bt_conn *conn)
{
    return ble_open_mode_enabled() && bt_gatt_is_subscribed(conn, &attrs[6], BT_GATT_CCC_NOTIFY) ? &attrs[6] : NULL;
}
void ble_dev_button(struct bt_conn *conn, const void *data, uint16_t len)
{
    if (ble_open_mode_enabled() && bt_gatt_is_subscribed(conn, &attrs[9], BT_GATT_CCC_NOTIFY)) {
        bt_gatt_notify(conn, &attrs[9], data, len);
    }
}
static void disconnected(struct bt_conn *conn, uint8_t reason)
{
    k_mutex_lock(&control_lock, K_FOREVER);
    if (requester == conn)
        cancel_request();
    k_mutex_unlock(&control_lock);
}
static struct bt_conn_cb callbacks = {.disconnected = disconnected};
static int load_switch(const char *key, size_t len, settings_read_cb read_cb, void *arg, void *param)
{
    uint8_t value;
    if (!key && len == 1 && read_cb(arg, &value, 1) == 1 && value == 1)
        atomic_set(&enabled, 1);
    return 0;
}
int ble_open_mode_start(void)
{
    int err = settings_load_subtree_direct(SWITCH_KEY, load_switch, NULL);
    if (err)
        atomic_clear(&enabled);
    err = bt_conn_cb_register(&callbacks);
    return err ? err : bt_gatt_service_register(&service);
}
#endif
