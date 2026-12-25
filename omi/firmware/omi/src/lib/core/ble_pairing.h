#ifndef BLE_PAIRING_H
#define BLE_PAIRING_H

#include <stdbool.h>
#include <stdint.h>

struct bt_conn;

/*
 * One owner.
 *
 * An unpaired pendant bonds with the first phone; after that no other phone can
 * pair until the owner removes the bond (pairing_policy.h). In normal mode the
 * protected attributes and MCUmgr SMP require an encrypted link, so an encrypted
 * link is the owner's bond. Ordinary reconnects use the stock Zephyr bond store.
 *
 * Removing the bond (Unpair from the owner's app, the reset gesture, and the
 * one-time migration that clears bonds left by older firmware) is verified: the
 * stored records are counted again after the deletion. Until a removal is
 * proven, a durable marker makes every boot repeat the clear before advertising
 * starts, so a key that survived a failed deletion is never usable.
 */

/* Normal boot, after settings_load() and before advertising. Registers the
 * pairing callbacks and finishes any pending bond clear. Fails only when the
 * callbacks cannot be registered; the caller must then not advertise. A clear
 * that is not proven keeps every link closed (ble_pairing_clear_failed()) while
 * recording continues, until the reset gesture or the next boot completes it. */
int ble_pairing_start(void);

/* SAFE boot: refuse every new pairing. A phone whose bond was loaded still
 * re-encrypts; any other phone uses the open update channel without pairing. */
int ble_pairing_start_safe(void);

/* Unpair from the owner's bonded, encrypted link: the verified clear of the
 * reset gesture, after the write is answered. -EACCES on any other link. */
int ble_pairing_request_unpair(struct bt_conn *conn);

/* Button gestures. */
bool ble_pairing_single_tap(int64_t press_ms); /* true when the tap confirmed developer open mode */
void ble_pairing_reset(void);                  /* double tap, then hold: verified clear of every bond */

/* The link may carry protected data: encrypted, from the bonded phone. */
bool ble_link_secure(struct bt_conn *conn);

/* For the LED: a bond clear could not be proven. */
bool ble_pairing_clear_failed(void);

#endif // BLE_PAIRING_H
