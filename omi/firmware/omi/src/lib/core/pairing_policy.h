#ifndef PAIRING_POLICY_H
#define PAIRING_POLICY_H

#include <stdbool.h>
#include <stdint.h>

/* Who may create a new bond. Kept free of Zephyr so tests/test_pairing_policy.c
 * can run it on the host.
 *
 * One owner. A phone that already holds the bond re-encrypts with its key and
 * never pairs again. An unpaired pendant (new, reset, unpaired from the app, or
 * just migrated) admits the first phone that bonds. Once it holds a bond, no
 * other phone can pair until that bond is removed: Unpair in the owner's app,
 * or the reset gesture on the pendant.
 *
 * Enrollment stays closed until a pending bond clear (migration, reset or
 * unpair) is proven complete, so the retry of an unfinished clear can never
 * remove a bond made after it. SAFE never opens enrollment: its update channel
 * needs no pairing (docs/safe-mode.md).
 */

/* SMP AuthReq bonding flags (Core Spec Vol 3, Part H, 3.5.1). */
#define PAIRING_AUTH_REQ_BONDING 0x01U

typedef enum {
    PAIRING_ADMIT = 0,
    PAIRING_REFUSE_CLOSED,
    PAIRING_REFUSE_NOT_BONDING,
    PAIRING_REFUSE_OWNED,
} pairing_admit_t;

static inline pairing_admit_t pairing_admits(bool enrollment_ready, uint8_t auth_req, uint32_t bonds_stored)
{
    if (!enrollment_ready) {
        return PAIRING_REFUSE_CLOSED;
    }
    if ((auth_req & PAIRING_AUTH_REQ_BONDING) == 0U) {
        return PAIRING_REFUSE_NOT_BONDING;
    }
    return bonds_stored != 0U ? PAIRING_REFUSE_OWNED : PAIRING_ADMIT;
}

#endif // PAIRING_POLICY_H
