#ifndef PAIRING_WINDOW_H
#define PAIRING_WINDOW_H

#include <stdbool.h>
#include <stdint.h>

/* Who may create a new bond. Kept free of Zephyr so tests/test_pairing_window.c
 * can run it on the host.
 *
 * One owner. A central that already holds the bond re-encrypts with its key
 * and never pairs again. A new bond is admitted only while the pendant has no
 * bond at all:
 *
 * - Normal boot: an unpaired pendant (new, reset, unpaired from the app, or
 *   just migrated) admits the first bonding central. Once it holds a bond, no
 *   other central can pair until that bond is removed: Unpair in the owner's
 *   app, or the reset gesture on the pendant.
 * - SAFE boot: bonds are not loaded, so "unpaired" proves nothing. A central
 *   pairs only inside the recovery window, which the charger-hold entry opens
 *   (physical consent).
 *
 * Enrollment stays closed until a pending bond clear (migration, reset or
 * unpair) is proven complete, so the retry of an unfinished clear can never
 * remove a bond made after it.
 */

#define PAIRING_WINDOW_RECOVERY_MS (300U * 1000U)

/* SMP AuthReq bonding flags (Core Spec Vol 3, Part H, 3.5.1). */
#define PAIRING_AUTH_REQ_BONDING 0x01U

typedef enum {
    PAIRING_ADMIT = 0,
    PAIRING_REFUSE_CLOSED,
    PAIRING_REFUSE_NOT_BONDING,
    PAIRING_REFUSE_OWNED,
} pairing_admit_t;

typedef struct {
    bool enrollment_ready;
    /* Normal boot: an unpaired pendant admits its first bond. False in SAFE. */
    bool unpaired_admits;
    /* SAFE recovery window. */
    bool open;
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
static inline bool pairing_window_open(pairing_window_t *w, int64_t now_ms, uint32_t duration_ms)
{
    if (!w->enrollment_ready) {
        w->open = false;
        return false;
    }
    w->open = true;
    w->closes_at_ms = now_ms + (int64_t) duration_ms;
    return true;
}

static inline bool pairing_window_is_open(pairing_window_t *w, int64_t now_ms)
{
    if (w->open && now_ms >= w->closes_at_ms) {
        w->open = false;
    }
    return w->open && w->enrollment_ready;
}

/* Admission for an incoming pairing request: a bonding request, on a pendant
 * that holds no bond, on a normal boot or inside the SAFE recovery window. */
static inline pairing_admit_t
pairing_window_admits(pairing_window_t *w, int64_t now_ms, uint8_t auth_req, uint32_t bonds_stored)
{
    if (!w->enrollment_ready) {
        return PAIRING_REFUSE_CLOSED;
    }
    if ((auth_req & PAIRING_AUTH_REQ_BONDING) == 0U) {
        return PAIRING_REFUSE_NOT_BONDING;
    }
    if (bonds_stored != 0U) {
        return PAIRING_REFUSE_OWNED;
    }
    if (w->unpaired_admits || pairing_window_is_open(w, now_ms)) {
        return PAIRING_ADMIT;
    }
    return PAIRING_REFUSE_CLOSED;
}

/* The bond is made: the recovery window has done its job. */
static inline void pairing_window_bonded(pairing_window_t *w)
{
    w->open = false;
}

#endif // PAIRING_WINDOW_H
