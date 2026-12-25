#include <assert.h>
#include <errno.h>
#include <setjmp.h>
#include <stdio.h>

#include "../src/lib/core/open_consent.h"

#define BOND_RESET_PENDING 3
#define BOND_CLEAR_PENDING 1
#define BOND_CLEAR_DONE 2
#define LOG_ERR(...)
#define LOG_INF(...)
static int marker, keys, dev, cut, step;
static bool ready, clear_failed;
static int register_error, clear_error;
static jmp_buf boot;
static void interrupt_after_write(void)
{
    if (++step == cut)
        longjmp(boot, 1);
}
static int marker_write(int m)
{
    marker = m;
    interrupt_after_write();
    return 0;
}
static int marker_state(void)
{
    return marker;
}
static int register_callbacks(void)
{
    return register_error;
}
static void set_ready(bool value, bool failed)
{
    ready = value;
    clear_failed = failed;
}
static int ble_open_mode_disable(void)
{
    dev = 0;
    interrupt_after_write();
    return 0;
}
static int clear_bonds_verified(void)
{
    if (clear_error)
        return clear_error;
    keys = 0;
    interrupt_after_write();
    return 0;
}
#include "clear.inc"

int main(void)
{
    for (cut = 1; cut <= 4; cut++) {
        marker = step = 0;
        keys = 1;
        dev = 1;
        ready = false;
        if (!setjmp(boot)) {
            ble_pairing_start();
            assert(false);
        }
        assert(!ready);
        assert(ble_pairing_start() == 0);
        assert(marker == BOND_CLEAR_DONE && !keys && !dev && ready);
        assert(ble_pairing_start() == 0 && ready);
    }
    marker = BOND_RESET_PENDING;
    cut = -1;
    keys = 2;
    assert(ble_pairing_start() == 0 && marker == BOND_CLEAR_DONE && !keys && ready);

    /* A clear that is not proven keeps links closed and is retried at the next
     * boot, but it is not a boot failure: recording goes on. */
    marker = 0;
    keys = 1;
    clear_error = -EIO;
    assert(ble_pairing_start() == 0 && !ready && clear_failed && marker == BOND_CLEAR_PENDING && keys == 1);
    clear_error = 0;
    assert(ble_pairing_start() == 0 && ready && !clear_failed && marker == BOND_CLEAR_DONE && !keys);

    /* An unreadable marker proves nothing: no bond is deleted, links stay closed. */
    marker = -EIO;
    keys = 1;
    assert(ble_pairing_start() == 0 && !ready && clear_failed && keys == 1 && marker == -EIO);

    /* Without the pairing policy the caller must not advertise. */
    marker = BOND_CLEAR_DONE;
    register_error = -EIO;
    ready = false;
    assert(ble_pairing_start() == -EIO && !ready);

    /* Developer access needs a tap after the request, on the same secure link. */
    assert(open_consent_valid(true, true, 10, 14, 1));
    assert(!open_consent_valid(false, true, 10, 14, 1));
    assert(!open_consent_valid(true, false, 10, 14, 1));
    assert(!open_consent_valid(true, true, 10, 15001, 1));
    assert(!open_consent_valid(true, true, 1, 100, 5));
    puts("Migration resume and physical confirmation checks passed");
}
