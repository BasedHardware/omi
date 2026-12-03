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
#define MAX_BONDS 4U

static pairing_window_t ready_window(void)
{
    pairing_window_t w;
    memset(&w, 0, sizeof(w));
    pairing_window_set_ready(&w, true);
    return w;
}

static void test_closed_by_default(void)
{
    pairing_window_t w = ready_window();
    check(pairing_window_admits(&w, 0, BONDING, 1, MAX_BONDS, false) == PAIRING_REFUSE_CLOSED,
          "a paired pendant admits no new bond without a window");
}

static void test_unpaired_admits_first_bond(void)
{
    pairing_window_t w = ready_window();
    check(pairing_window_admits(&w, 0, BONDING, 0, MAX_BONDS, false) == PAIRING_ADMIT,
          "an unpaired pendant admits the first bonding pairing without a window");
    check(pairing_window_admits(&w, 0, 0, 0, MAX_BONDS, false) == PAIRING_REFUSE_NOT_BONDING,
          "an unpaired pendant still refuses a pairing that would not bond");
    check(pairing_window_admits(&w, 0, BONDING, 1, MAX_BONDS, false) == PAIRING_REFUSE_CLOSED,
          "after the first bond, the next central needs a window");
}

static void test_not_ready_never_opens(void)
{
    pairing_window_t w;
    memset(&w, 0, sizeof(w));
    check(!pairing_window_open(&w, 0, PAIRING_WINDOW_FIRST_SETUP, PAIRING_WINDOW_NORMAL_MS),
          "a window does not open while a bond clear is pending");
    check(pairing_window_admits(&w, 0, BONDING, 0, MAX_BONDS, false) == PAIRING_REFUSE_CLOSED,
          "pending clear refuses pairing");

    pairing_window_t open = ready_window();
    pairing_window_open(&open, 0, PAIRING_WINDOW_ADD_DEVICE, PAIRING_WINDOW_NORMAL_MS);
    pairing_window_set_ready(&open, false);
    check(pairing_window_admits(&open, 1, BONDING, 0, MAX_BONDS, false) == PAIRING_REFUSE_CLOSED,
          "losing readiness closes an open window");
}

static void test_open_admits_one_bond(void)
{
    pairing_window_t w = ready_window();
    check(pairing_window_open(&w, 1000, PAIRING_WINDOW_FIRST_SETUP, PAIRING_WINDOW_NORMAL_MS), "window opens");
    check(pairing_window_admits(&w, 2000, BONDING, 0, MAX_BONDS, false) == PAIRING_ADMIT,
          "bonding request inside the window is admitted");
    pairing_window_bonded(&w);
    check(pairing_window_admits(&w, 3000, BONDING, 1, MAX_BONDS, false) == PAIRING_REFUSE_CLOSED,
          "one authorization per bond: the window closes after a bond");
}

static void test_window_times_out(void)
{
    pairing_window_t w = ready_window();
    pairing_window_open(&w, 0, PAIRING_WINDOW_ADD_DEVICE, PAIRING_WINDOW_NORMAL_MS);
    check(pairing_window_admits(&w, PAIRING_WINDOW_NORMAL_MS - 1, BONDING, 1, MAX_BONDS, false) == PAIRING_ADMIT,
          "admitted just before the timeout");
    check(pairing_window_admits(&w, PAIRING_WINDOW_NORMAL_MS, BONDING, 1, MAX_BONDS, false) == PAIRING_REFUSE_CLOSED,
          "refused at the timeout");
}

static void test_non_bonding_refused(void)
{
    pairing_window_t w = ready_window();
    pairing_window_open(&w, 0, PAIRING_WINDOW_FIRST_SETUP, PAIRING_WINDOW_NORMAL_MS);
    check(pairing_window_admits(&w, 1, 0, 0, MAX_BONDS, false) == PAIRING_REFUSE_NOT_BONDING,
          "a pairing that would not bond is refused");
    check(pairing_window_is_open(&w, 1), "a refused non-bonding request leaves the window open");
}

static void test_full_table(void)
{
    pairing_window_t w = ready_window();
    pairing_window_open(&w, 0, PAIRING_WINDOW_ADD_DEVICE, PAIRING_WINDOW_NORMAL_MS);
    check(pairing_window_admits(&w, 1, BONDING, MAX_BONDS, MAX_BONDS, false) == PAIRING_REFUSE_FULL,
          "a new peer is refused when the bond table is full");
    check(pairing_window_admits(&w, 1, BONDING, MAX_BONDS, MAX_BONDS, true) == PAIRING_ADMIT,
          "a bonded peer re-pairing into its own slot is not refused as full");
}

static void test_displacement(void)
{
    pairing_window_t w = ready_window();
    check(!pairing_window_displaces(&w, 0, true), "no displacement without a window");
    pairing_window_open(&w, 0, PAIRING_WINDOW_FIRST_SETUP, PAIRING_WINDOW_NORMAL_MS);
    check(!pairing_window_displaces(&w, 1, true), "first-setup window does not displace");
    pairing_window_open(&w, 0, PAIRING_WINDOW_RECOVERY, PAIRING_WINDOW_RECOVERY_MS);
    check(!pairing_window_displaces(&w, 1, true), "recovery window does not displace");
    pairing_window_open(&w, 0, PAIRING_WINDOW_ADD_DEVICE, PAIRING_WINDOW_NORMAL_MS);
    check(pairing_window_displaces(&w, 1, true), "add-device window displaces a bonded peer");
    check(!pairing_window_displaces(&w, 1, false), "add-device window keeps a new peer");
    pairing_window_bonded(&w);
    check(!pairing_window_displaces(&w, 2, true), "no displacement once the new bond is made");
    pairing_window_open(&w, 0, PAIRING_WINDOW_ADD_DEVICE, PAIRING_WINDOW_NORMAL_MS);
    check(!pairing_window_displaces(&w, PAIRING_WINDOW_NORMAL_MS, true), "no displacement after the timeout");
}

int main(void)
{
    test_closed_by_default();
    test_unpaired_admits_first_bond();
    test_not_ready_never_opens();
    test_open_admits_one_bond();
    test_window_times_out();
    test_non_bonding_refused();
    test_full_table();
    test_displacement();

    if (failures) {
        printf("\n%d check(s) failed\n", failures);
        return 1;
    }
    printf("\nall pairing window checks passed\n");
    return 0;
}
