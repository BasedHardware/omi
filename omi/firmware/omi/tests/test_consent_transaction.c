#include <assert.h>
#include <errno.h>
#include <setjmp.h>
#include <stdio.h>

#include "../src/lib/core/open_consent.h"
#include "../src/lib/core/pairing_window.h"

#define BOND_RESET_PENDING 3
#define BOND_CLEAR_PENDING 1
#define BOND_CLEAR_DONE 2
#define LOG_ERR(...)
#define LOG_INF(...)
static int marker, keys, dev, cut, step;
static bool ready;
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
    return 0;
}
static unsigned windows;
static void open_window(pairing_window_kind_t kind, int ms)
{
    assert(kind == PAIRING_WINDOW_FIRST_SETUP && ms == 120000);
    windows++;
}
static void set_ready(bool value, bool failed)
{
    (void) failed;
    ready = value;
}
static int ble_open_mode_disable(void)
{
    dev = 0;
    interrupt_after_write();
    return 0;
}
static int clear_bonds_verified(void)
{
    keys = 0;
    interrupt_after_write();
    return 0;
}
#include "clear.inc"

int main(void)
{
    for (cut = 1; cut <= 4; cut++) {
        marker = step = windows = 0;
        keys = 4;
        dev = 1;
        ready = false;
        if (!setjmp(boot)) {
            ble_pairing_start();
            assert(false);
        }
        assert(!ready);
        assert(ble_pairing_start() == 0);
        assert(marker == BOND_CLEAR_DONE && !keys && !dev);
        assert(windows == (cut < 4 ? 1u : 0u));
        assert(ble_pairing_start() == 0 && windows == (cut < 4 ? 1u : 0u));
    }
    marker = BOND_RESET_PENDING;
    cut = -1;
    windows = 0;
    assert(ble_pairing_start() == 0 && windows == 0);
    int64_t request = 1000;
    assert(!pairing_consume_add(&request, 900, 1001));
    assert(pairing_consume_add(&request, 1002, 1003));
    assert(!pairing_consume_add(&request, 2000, 2001));
    request = 0;
    assert(!pairing_consume_add(&request, 60000, 60001));
    assert(open_consent_valid(true, true, 10, 14, 1));
    assert(!open_consent_valid(false, true, 10, 14, 1));
    assert(!open_consent_valid(true, false, 10, 14, 1));
    assert(!open_consent_valid(true, true, 10, 15001, 1));
    assert(!open_consent_valid(true, true, 1, 100, 5));
    puts("Migration resume and physical confirmation checks passed");
}
