#ifndef PAIRING_WINDOW_H
#define PAIRING_WINDOW_H

#include <stdbool.h>
#include <stdint.h>

/* Who may create a new bond. Kept free of Zephyr so tests/test_pairing_window.c
 * can run it on the host.
 *
 * Owner consent, not vendor lock. A central that already holds a bond
 * re-encrypts with its key and never needs a window. A new bond needs one of:
 *
 * - Unpaired pendant (new, reset, or just migrated): the first bonding central
 *   is admitted without a window. Once one bond exists this path is closed.
 * - Add device: a request from a bonded, encrypted link, or the triple tap
 *   when no paired device is at hand. It admits one new bond.
 * - Reset: the reset gesture clears every bond (verified), which makes the
 *   pendant unpaired again.
 * - Recovery: the charger-hold SAFE entry.
 *
 * Every window admits exactly one bonding pairing and closes once that bond
 * is made, or when it times out. Enrollment stays closed until a pending bond
 * clear (migration or reset) is proven complete, so the retry of an
 * unfinished clear can never remove a bond made after it.
 */

#define PAIRING_WINDOW_NORMAL_MS (120U * 1000U)
#define PAIRING_WINDOW_RECOVERY_MS (300U * 1000U)

/* SMP AuthReq bonding flags (Core Spec Vol 3, Part H, 3.5.1). */
#define PAIRING_AUTH_REQ_BONDING 0x01U

typedef enum {
    PAIRING_WINDOW_FIRST_SETUP = 0,
    PAIRING_WINDOW_ADD_DEVICE,
    PAIRING_WINDOW_RESET,
    PAIRING_WINDOW_RECOVERY,
} pairing_window_kind_t;

typedef enum {
    PAIRING_ADMIT = 0,
    PAIRING_REFUSE_CLOSED,
    PAIRING_REFUSE_NOT_BONDING,
    PAIRING_REFUSE_FULL,
} pairing_admit_t;

typedef struct {
    bool enrollment_ready;
    bool open;
    pairing_window_kind_t kind;
    int64_t closes_at_ms;
} pairing_window_t;

static inline void pairing_window_set_ready(pairing_window_t *w, bool ready)
{
    w->enrollment_ready = ready;
    if (!ready) {
        w->open = false;
    }
}

/* Returns false, and leaves the window closed, while enrollment is not ready. */
static inline bool
pairing_window_open(pairing_window_t *w, int64_t now_ms, pairing_window_kind_t kind, uint32_t duration_ms)
{
    if (!w->enrollment_ready) {
        w->open = false;
        return false;
    }
    w->open = true;
    w->kind = kind;
    w->closes_at_ms = now_ms + (int64_t) duration_ms;
    return true;
}

static inline void pairing_window_close(pairing_window_t *w)
{
    w->open = false;
}

static inline bool pairing_window_is_open(pairing_window_t *w, int64_t now_ms)
{
    if (w->open && now_ms >= w->closes_at_ms) {
        w->open = false;
    }
    return w->open && w->enrollment_ready;
}

/* Admission for an incoming pairing request: a bonding request, inside an
 * open window, with room in the bond table. A peer that already holds a bond
 * re-pairs into its own slot, so it never counts as full. */
static inline pairing_admit_t pairing_window_admits(pairing_window_t *w,
                                                    int64_t now_ms,
                                                    uint8_t auth_req,
                                                    uint32_t bonds_stored,
                                                    uint32_t max_bonds,
                                                    bool peer_has_bond)
{
    if (!w->enrollment_ready) {
        return PAIRING_REFUSE_CLOSED;
    }
    if ((auth_req & PAIRING_AUTH_REQ_BONDING) == 0U) {
        return PAIRING_REFUSE_NOT_BONDING;
    }
    /* An unpaired pendant belongs to whoever pairs first; the owner reclaims a
     * pendant someone else took with the reset gesture. */
    if (bonds_stored == 0U) {
        return PAIRING_ADMIT;
    }
    if (!pairing_window_is_open(w, now_ms)) {
        return PAIRING_REFUSE_CLOSED;
    }
    if (!peer_has_bond && bonds_stored >= max_bonds) {
        return PAIRING_REFUSE_FULL;
    }
    return PAIRING_ADMIT;
}

/* One authorization per bond: a completed bonding pairing closes the window. */
static inline void pairing_window_bonded(pairing_window_t *w)
{
    w->open = false;
}

/* With one connection slot, a bonded central that reconnects automatically
 * (a desktop app, the phone that is already paired) would hold the only link
 * for the whole add-device window. While that window is open, a link from an
 * already bonded peer is dropped so the new device can connect. */
static inline bool pairing_window_displaces(pairing_window_t *w, int64_t now_ms, bool peer_has_bond)
{
    return peer_has_bond && pairing_window_is_open(w, now_ms) && w->kind == PAIRING_WINDOW_ADD_DEVICE;
}

#endif // PAIRING_WINDOW_H
