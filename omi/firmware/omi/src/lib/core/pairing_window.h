#ifndef PAIRING_WINDOW_H
#define PAIRING_WINDOW_H

#include <stdbool.h>
#include <stdint.h>

/* Who may create a new bond, kept free of Zephyr so tests/test_pairing_window.c
 * can run it on the host.
 *
 * A phone may pair only while a window opened by a physical action on the
 * pendant is open: the pairing gesture in normal mode, or the charger-hold
 * entry into SAFE. A phone that already holds the bond re-encrypts with its
 * key and never needs a window. Enrollment stays impossible until the bond
 * migration is durably complete, so a migration still to run cannot remove
 * a bond made after it. The window admits one bonding pairing and closes once
 * that bond is durable, or when it times out.
 */

#define PAIRING_WINDOW_NORMAL_MS (120U * 1000U)
#define PAIRING_WINDOW_RECOVERY_MS (300U * 1000U)

/* SMP AuthReq bonding flags (Core Spec Vol 3, Part H, 3.5.1). */
#define PAIRING_AUTH_REQ_BONDING 0x01U

typedef struct {
    bool enrollment_ready;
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

/* Returns false when enrollment is not ready and the window stays closed. */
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

/* Admission for an incoming pairing request: only a bonding request inside
 * an open window. */
static inline bool pairing_window_admits(pairing_window_t *w, int64_t now_ms, uint8_t auth_req)
{
    return pairing_window_is_open(w, now_ms) && (auth_req & PAIRING_AUTH_REQ_BONDING) != 0U;
}

#endif // PAIRING_WINDOW_H
