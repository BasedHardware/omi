#include <stdio.h>
#include <string.h>

#include "../src/lib/core/pairing_window.h"

static int failures = 0;

static void check(int condition, const char *what)
{
    if (!condition) {
        printf("FAIL: %s\n", what);
        failures++;
    } else {
        printf("ok: %s\n", what);
    }
}

#define BONDING PAIRING_AUTH_REQ_BONDING

static pairing_window_t normal_boot(void)
{
    pairing_window_t w;
    memset(&w, 0, sizeof(w));
    w.unpaired_admits = true;
    pairing_window_set_ready(&w, true);
    return w;
}

static pairing_window_t safe_boot(void)
{
    pairing_window_t w;
    memset(&w, 0, sizeof(w));
    pairing_window_set_ready(&w, true);
    return w;
}

static void test_unpaired_admits_first_bond(void)
{
    pairing_window_t w = normal_boot();
    check(pairing_window_admits(&w, 0, BONDING, 0) == PAIRING_ADMIT, "an unpaired pendant admits the first bond");
    check(pairing_window_admits(&w, 0, 0, 0) == PAIRING_REFUSE_NOT_BONDING, "a non-bonding request is refused");
}

static void test_owned_refuses_every_new_bond(void)
{
    pairing_window_t w = normal_boot();
    check(pairing_window_admits(&w, 0, BONDING, 1) == PAIRING_REFUSE_OWNED,
          "a pendant with an owner refuses another central");
    check(pairing_window_admits(&w, 10 * 60 * 1000, BONDING, 1) == PAIRING_REFUSE_OWNED, "at any time");
}

static void test_not_ready_refuses(void)
{
    pairing_window_t w = normal_boot();
    pairing_window_set_ready(&w, false);
    check(pairing_window_admits(&w, 0, BONDING, 0) == PAIRING_REFUSE_CLOSED,
          "an unproven bond clear keeps enrollment closed");
    check(!pairing_window_open(&w, 0, PAIRING_WINDOW_RECOVERY_MS), "no recovery window while not ready");
}

static void test_safe_needs_the_recovery_window(void)
{
    pairing_window_t w = safe_boot();
    check(pairing_window_admits(&w, 0, BONDING, 0) == PAIRING_REFUSE_CLOSED,
          "SAFE without the charger hold admits nobody, though no bond is loaded");
    check(pairing_window_open(&w, 1000, PAIRING_WINDOW_RECOVERY_MS), "the charger hold opens the recovery window");
    check(pairing_window_admits(&w, 2000, BONDING, 0) == PAIRING_ADMIT, "inside the window a phone pairs");
    check(pairing_window_admits(&w, 2000, BONDING, 1) == PAIRING_REFUSE_OWNED, "one session bond only");
    pairing_window_bonded(&w);
    check(!pairing_window_is_open(&w, 3000), "the bond closes the window");
    pairing_window_open(&w, 0, PAIRING_WINDOW_RECOVERY_MS);
    check(pairing_window_admits(&w, PAIRING_WINDOW_RECOVERY_MS, BONDING, 0) == PAIRING_REFUSE_CLOSED,
          "the window times out");
}

int main(void)
{
    test_unpaired_admits_first_bond();
    test_owned_refuses_every_new_bond();
    test_not_ready_refuses();
    test_safe_needs_the_recovery_window();
    if (failures) {
        printf("%d pairing window check(s) failed\n", failures);
        return 1;
    }
    printf("All pairing window checks passed\n");
    return 0;
}
