#pragma once
#include <zephyr/bluetooth/gatt.h>
#ifdef CONFIG_OMI_BLE_OPEN_MODE
int ble_open_mode_start(void);
void ble_open_mode_cancel_request(void);
bool ble_open_mode_confirm(int64_t press_ms);
int ble_open_mode_disable(void);
bool ble_open_mode_enabled(void);
const struct bt_gatt_attr *ble_dev_audio(struct bt_conn *conn);
void ble_dev_button(struct bt_conn *conn, const void *data, uint16_t len);
#else
static inline void ble_open_mode_cancel_request(void) {}
static inline int ble_open_mode_start(void)
{
    return 0;
}
static inline bool ble_open_mode_confirm(int64_t press_ms)
{
    return false;
}
static inline int ble_open_mode_disable(void)
{
    return 0;
}
static inline bool ble_open_mode_enabled(void)
{
    return false;
}
static inline const struct bt_gatt_attr *ble_dev_audio(struct bt_conn *conn)
{
    ARG_UNUSED(conn);
    return NULL;
}
static inline void ble_dev_button(struct bt_conn *conn, const void *data, uint16_t len)
{
    ARG_UNUSED(conn);
    ARG_UNUSED(data);
    ARG_UNUSED(len);
}
#endif
