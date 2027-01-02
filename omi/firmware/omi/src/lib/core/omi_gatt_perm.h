#pragma once

#include <zephyr/bluetooth/gatt.h>

/* Link policy for the button events service and the power-off hold setting
 * (issue #25872). Open PR #26757 adds ble_perm.h, which maps OMI_GATT_PERM_* to
 * the _ENCRYPT variants under CONFIG_OMI_REQUIRE_BLE_ENCRYPTION, together with
 * transport_link_secure(), which every button notify must pass. Taking both when
 * present keeps these attributes on the same policy as 23BA7925 whichever PR
 * merges first; without them they match main (plain permissions, any link).
 * Delete this file once ble_perm.h is on main. */
#if __has_include("ble_perm.h")
#include "ble_perm.h"
#define OMI_LINK_ADMITTED(conn) transport_link_secure(conn)
#else
#define OMI_LINK_ADMITTED(conn) true
#define OMI_GATT_PERM_READ BT_GATT_PERM_READ
#define OMI_GATT_PERM_WRITE BT_GATT_PERM_WRITE
#define OMI_GATT_PERM_CCC (OMI_GATT_PERM_READ | OMI_GATT_PERM_WRITE)
#endif
