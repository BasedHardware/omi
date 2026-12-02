#ifndef BLE_PAIRING_H
#define BLE_PAIRING_H

#include <stdbool.h>
#include <stdint.h>

struct bt_conn;

/*
 * Physical consent, not vendor lock.
 *
 * A central can create a bond only inside a pairing window opened by a
 * physical action on the pendant (pairing_window.h). Protected attributes and
 * MCUmgr SMP require an encrypted link, so an encrypted link is a bond the
 * owner allowed. Ordinary reconnects use the stock Zephyr bond store.
 *
 * Removing bonds (the reset gesture, and the one-time migration that clears
 * bonds left by older firmware) is verified: the stored records are counted
 * again after the deletion. Until a removal is proven, a durable marker makes
 * every boot repeat the clear before advertising starts, so a key that
 * survived a failed deletion is never usable. Charger-hold recovery uses
 * a session-only bond when the settings partition is unavailable.
 */

/* Normal boot, after settings_load() and before advertising. Registers the
 * pairing callbacks and finishes any pending bond clear. */
int ble_pairing_start(void);

/* SAFE boot. Registers the pairing callbacks. Bonds are not loaded in SAFE, so
 * nothing can reconnect with a stored key; a phone pairs inside the recovery
 * window, which opens only when SAFE was entered by the charger hold on this
 * boot (physical consent). */
int ble_pairing_start_safe(bool entered_by_hold);

int ble_pairing_request_add(struct bt_conn *conn);

/* Button gestures. */
bool ble_pairing_single_tap(int64_t press_ms); /* opens the first-setup window when no bond is stored */
void ble_pairing_add_device(void);             /* triple tap */
void ble_pairing_reset(void);                  /* double tap, then hold: verified clear of every bond */

/* The link may carry protected data: encrypted (Security Level 2 or above). */
bool ble_link_secure(struct bt_conn *conn);

/* For the LED: a window is open, or a bond clear could not be proven. */
bool ble_pairing_window_open(void);
bool ble_pairing_clear_failed(void);

#endif // BLE_PAIRING_H
