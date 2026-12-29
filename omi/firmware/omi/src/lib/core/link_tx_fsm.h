#ifndef OMI_LINK_TX_FSM_H
#define OMI_LINK_TX_FSM_H

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/*
 * Explicit state machine for the BLE link lifecycle and its shared bulk-TX
 * permit gate (live audio pusher + offline storage sync).
 *
 * Replaces loose flags (current_connection, is_connected, advertising_started)
 * and the unsafe runtime k_sem_init(&audio_tx_sem) reset on disconnect:
 *  - Every connect/disconnect/stop bumps `generation`.
 *  - Bulk TX permits are bounded by MIN(tx_max, acl_tx_count) - reserved so
 *    bulk sync + live audio can never exhaust the controller ACL TX pool.
 *  - Late bt_gatt_notify_cb completions from a prior connection carry an old
 *    generation and are ignored rather than corrupting the next connection.
 *  - Failed connect callbacks (bt_err != 0) are rejected before taking a
 *    connection reference.
 */

enum omi_link_state {
    OMI_LINK_IDLE = 0,
    OMI_LINK_ADVERTISING = 1,
    OMI_LINK_CONNECTING = 2,
    OMI_LINK_CONNECTED = 3,
    OMI_LINK_STOPPED = 4,
};

struct omi_link_tx_fsm {
    enum omi_link_state state;
    uint32_t generation;
    uint8_t tx_capacity;
    uint8_t tx_in_flight;
    bool tx_open;
};

/* Compute safe bulk TX permit count strictly below the ACL TX buffer pool. */
uint8_t omi_link_tx_compute_capacity(uint16_t conn_tx_max, uint16_t acl_tx_count, uint16_t reserved_slots);

void omi_link_tx_fsm_init(struct omi_link_tx_fsm *fsm, uint8_t tx_capacity);

/* Returns true if the transition was accepted. */
bool omi_link_tx_fsm_on_adv_started(struct omi_link_tx_fsm *fsm);

/*
 * Handle BLE connected callback. Rejects bt_err != 0 and any state other than
 * ADVERTISING/IDLE. On success, enters CONNECTING, increments generation
 * (never 0), opens the TX gate with tx_in_flight = 0, and outputs out_gen.
 */
bool omi_link_tx_fsm_on_connected(struct omi_link_tx_fsm *fsm, uint8_t bt_err, uint32_t *out_gen);

/*
 * Promote CONNECTING -> CONNECTED only if generation still matches (guards
 * against a disconnect racing with async connection setup).
 */
bool omi_link_tx_fsm_on_ready(struct omi_link_tx_fsm *fsm, uint32_t generation);

/*
 * Handle BLE disconnected callback. Closes the TX gate, bumps generation,
 * zeroes tx_in_flight, and returns to ADVERTISING (unless already STOPPED).
 * Returns true if any waiters should be woken immediately.
 */
bool omi_link_tx_fsm_on_disconnected(struct omi_link_tx_fsm *fsm);

/*
 * Enter terminal STOPPED state (transport_off). Closes the TX gate, bumps
 * generation, and wakes all waiters.
 */
void omi_link_tx_fsm_on_stop(struct omi_link_tx_fsm *fsm);

/*
 * Try to acquire a bulk TX permit.
 * Returns:
 *   0           if a permit was acquired (out_gen receives its generation tag),
 *   -EAGAIN     if the gate is open but full (caller should wait for wake),
 *   -ECONNRESET if the gate is closed (disconnected or stopped).
 */
int omi_link_tx_try_acquire(struct omi_link_tx_fsm *fsm, uint32_t *out_gen);

/*
 * Release a previously acquired bulk TX permit. Stale releases from an earlier
 * generation are safely ignored. Returns true if an active permit was freed.
 */
bool omi_link_tx_release(struct omi_link_tx_fsm *fsm, uint32_t token_gen);

bool omi_link_tx_is_open(const struct omi_link_tx_fsm *fsm);

#ifdef __cplusplus
}
#endif

#endif /* OMI_LINK_TX_FSM_H */
