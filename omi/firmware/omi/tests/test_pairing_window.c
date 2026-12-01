/* Host test for the pairing admission policy in src/lib/core/pairing_window.h. */
#include <stdio.h>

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

int main(void)
{
    pairing_window_t w = {0};
    const uint8_t bonding = PAIRING_AUTH_REQ_BONDING;

    check(!pairing_window_admits(&w, 0, bonding), "no window, no pairing");

    check(!pairing_window_open(&w, 0, PAIRING_WINDOW_NORMAL_MS), "window cannot open before enrollment is ready");
    check(!pairing_window_admits(&w, 1, bonding), "unready enrollment admits nobody");

    pairing_window_set_ready(&w, true);
    check(!pairing_window_admits(&w, 1, bonding), "ready alone does not open a window");
    check(pairing_window_open(&w, 1000, PAIRING_WINDOW_NORMAL_MS), "physical action opens the window");
    check(pairing_window_admits(&w, 1000, bonding), "a bonding request inside the window is admitted");
    check(!pairing_window_admits(&w, 1000, 0), "a pairing that would not bond is refused");
    check(pairing_window_admits(&w, 1000 + PAIRING_WINDOW_NORMAL_MS - 1, bonding), "admitted until the last ms");
    check(!pairing_window_admits(&w, 1000 + PAIRING_WINDOW_NORMAL_MS, bonding), "the window expires");
    check(!pairing_window_admits(&w, 1000, bonding), "an expired window stays closed");

    check(pairing_window_open(&w, 5000, PAIRING_WINDOW_RECOVERY_MS), "recovery window opens");
    pairing_window_close(&w);
    check(!pairing_window_admits(&w, 5001, bonding), "the window closes once a bond is durable");

    check(pairing_window_open(&w, 9000, PAIRING_WINDOW_NORMAL_MS), "window reopens on another physical action");
    pairing_window_set_ready(&w, false);
    check(!pairing_window_admits(&w, 9001, bonding), "losing enrollment readiness closes the window");

    if (failures) {
        printf("\n%d check(s) failed\n", failures);
        return 1;
    }
    printf("\nall pairing window checks passed\n");
    return 0;
}
