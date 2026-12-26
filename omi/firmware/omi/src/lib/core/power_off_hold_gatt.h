#pragma once

#include <stdint.h>
#include <zephyr/bluetooth/gatt.h>

#include "omi_gatt_perm.h"
#include "settings.h"

/* Settings characteristic 19B10018: the button hold that powers the pendant
 * off, uint16 little-endian ms (issue #25872, docs/gatt-map.md). */

static inline ssize_t power_off_hold_gatt_write(const void *buf, uint16_t len, uint16_t offset)
{
    if (offset != 0) {
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_OFFSET);
    }
    if (len != sizeof(uint16_t)) {
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
    }
    const uint8_t *bytes = buf;
    uint16_t hold_ms = (uint16_t) (bytes[0] | (bytes[1] << 8));
    if (!app_settings_power_off_hold_valid(hold_ms)) {
        return BT_GATT_ERR(BT_ATT_ERR_VALUE_NOT_ALLOWED);
    }
    /* A failed save keeps the previous value, which reads back unchanged. */
    if (app_settings_save_power_off_hold_ms(hold_ms)) {
        return BT_GATT_ERR(BT_ATT_ERR_UNLIKELY);
    }
    return len;
}

static inline void power_off_hold_gatt_value(uint8_t out[2])
{
    uint16_t hold_ms = app_settings_get_power_off_hold_ms();
    out[0] = (uint8_t) hold_ms;
    out[1] = (uint8_t) (hold_ms >> 8);
}
