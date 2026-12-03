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
static pairing_window_t window;
struct k_spinlock {
    int unused;
};
typedef int k_spinlock_key_t;
static struct k_spinlock lock;
static k_spinlock_key_t k_spin_lock(struct k_spinlock *l)
{
    (void) l;
    return 0;
}
static void k_spin_unlock(struct k_spinlock *l, k_spinlock_key_t key)
{
    (void) l;
    (void) key;
}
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
    assert(window.unpaired_admits);
    assert(open_consent_valid(true, true, 10, 14, 1));
    assert(!open_consent_valid(false, true, 10, 14, 1));
    assert(!open_consent_valid(true, false, 10, 14, 1));
    assert(!open_consent_valid(true, true, 10, 15001, 1));
    assert(!open_consent_valid(true, true, 1, 100, 5));
    puts("Migration resume and physical confirmation checks passed");
}
