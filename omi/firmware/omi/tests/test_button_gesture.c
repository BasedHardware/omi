#include <stdio.h>
#include <string.h>

#include "../src/lib/core/button_gesture.h"

/* run_ble_policy_tests.sh passes the poll interval and the gesture times from
 * button.c, and links the firmware's button state machine (button_fsm.c). */
#ifndef TICK_MS
#define TICK_MS 40
#endif
#ifndef TAP_MAX_MS
#define TAP_MAX_MS 300
#endif
#ifndef DOUBLE_TAP_WINDOW_MS
#define DOUBLE_TAP_WINDOW_MS 600
#endif
#ifndef LONG_PRESS_MS
#define LONG_PRESS_MS 3000
#endif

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

/* The same two steps, in the same order, as check_button_level() in button.c:
 * a long press clears the bond when the arm says so, and powers off otherwise. */
typedef struct {
    struct omi_button_fsm fsm;
    button_unpair_arm_t arm;
    int64_t uptime_ms;
    bool saw_clear_bonds;
    bool saw_power_off;
    int long_presses;
    int single_taps;
    int double_taps;
} harness_t;

static void harness_init(harness_t *h)
{
    memset(h, 0, sizeof(*h));
    omi_button_fsm_init(&h->fsm,
                        (struct omi_button_fsm_config){
                            .tap_max_ms = TAP_MAX_MS,
                            .double_tap_window_ms = DOUBLE_TAP_WINDOW_MS,
                            .long_press_ms = LONG_PRESS_MS,
                        });
}

static void run_ticks(harness_t *h, bool pressed, int ticks)
{
    for (int i = 0; i < ticks; i++) {
        enum omi_button_fsm_event ev = omi_button_fsm_step(&h->fsm, pressed, h->uptime_ms);
        bool clear = button_unpair_step(&h->arm, pressed, ev, h->uptime_ms);
        h->uptime_ms += TICK_MS;
        if (ev == OMI_BTN_EV_LONG_PRESS) {
            h->long_presses++;
            if (clear) {
                h->saw_clear_bonds = true;
            } else {
                h->saw_power_off = true;
            }
        } else if (clear) {
            check(0, "a bond clear is only ever reported with a long press");
        }
        if (ev == OMI_BTN_EV_SINGLE_TAP) {
            h->single_taps++;
        }
        if (ev == OMI_BTN_EV_DOUBLE_TAP) {
            h->double_taps++;
        }
    }
}

static void run_ms(harness_t *h, bool pressed, int ms)
{
    run_ticks(h, pressed, ms / TICK_MS);
}

static void tap(harness_t *h)
{
    run_ms(h, true, 120);
    run_ms(h, false, 120);
}

/*
 * Regression: a single tap followed by a press-and-hold must power the device
 * off, never clear BLE bonds. The first implementation armed the bond clear on
 * the button-down edge of any press that landed inside the double-tap window,
 * so tap-then-hold wiped the bond instead of powering off.
 */
static void test_tap_then_hold_powers_off(void)
{
    harness_t h;
    harness_init(&h);

    tap(&h);
    run_ms(&h, true, 3600);
    run_ms(&h, false, 200);

    check(!h.saw_clear_bonds, "tap-then-hold does not clear bonds");
    check(h.saw_power_off, "tap-then-hold powers off");
}

static void test_double_tap_then_hold_clears_bonds(void)
{
    harness_t h;
    harness_init(&h);

    tap(&h);
    tap(&h);
    check(h.double_taps == 1, "double tap detected");

    run_ms(&h, true, 3600);
    run_ms(&h, false, 200);

    check(h.saw_clear_bonds, "double-tap-then-hold clears bonds");
    check(!h.saw_power_off, "double-tap-then-hold does not power off");
}

static void test_plain_hold_powers_off(void)
{
    harness_t h;
    harness_init(&h);

    run_ms(&h, true, 3600);
    run_ms(&h, false, 200);

    check(h.saw_power_off, "plain hold powers off");
    check(!h.saw_clear_bonds, "plain hold does not clear bonds");
}

static void test_arm_expires_after_window(void)
{
    harness_t h;
    harness_init(&h);

    tap(&h);
    tap(&h);
    check(h.arm.armed, "arm set by double tap");

    run_ms(&h, false, BUTTON_GESTURE_UNPAIR_ARM_WINDOW_MS + 300);
    check(!h.arm.armed, "arm expires after the wall-clock window");

    run_ms(&h, true, 3600);
    run_ms(&h, false, 200);

    check(!h.saw_clear_bonds, "expired arm does not clear bonds");
    check(h.saw_power_off, "expired arm falls back to power off");
}

static void test_single_tap_disarms(void)
{
    harness_t h;
    harness_init(&h);

    tap(&h);
    tap(&h);
    check(h.arm.armed, "arm set by double tap");

    tap(&h);
    run_ms(&h, false, 600);
    check(!h.arm.armed, "a following single tap disarms");

    run_ms(&h, true, 3600);
    run_ms(&h, false, 200);
    check(!h.saw_clear_bonds, "disarmed hold does not clear bonds");
    check(h.saw_power_off, "disarmed hold powers off");
}

/* Boundary: a press first observed just past the arm window must not clear,
 * even when it is then held for a full long press. */
static void test_press_just_past_window_powers_off(void)
{
    harness_t h;
    harness_init(&h);

    tap(&h);
    tap(&h);
    check(h.arm.armed, "arm set by double tap");
    const int64_t armed_at = h.arm.arm_uptime_ms;
    while (h.uptime_ms - armed_at < BUTTON_GESTURE_UNPAIR_ARM_WINDOW_MS + 40) {
        run_ticks(&h, false, 1);
    }
    run_ms(&h, true, 3600);
    run_ms(&h, false, 200);

    check(!h.saw_clear_bonds, "press first seen past the window does not clear bonds");
    check(h.saw_power_off, "press first seen past the window powers off");
}

/* Only the press immediately after the double tap may clear: releasing it
 * early uses up the arm, so a later hold inside the window powers off. */
static void test_interrupted_hold_consumes_arm(void)
{
    harness_t h;
    harness_init(&h);

    tap(&h);
    tap(&h);
    run_ms(&h, true, 1500);
    run_ms(&h, false, 400);
    check(!h.arm.armed, "an interrupted hold consumes the arm");

    run_ms(&h, true, 3600);
    run_ms(&h, false, 200);
    check(!h.saw_clear_bonds, "a hold after an interrupted hold does not clear bonds");
    check(h.saw_power_off, "a hold after an interrupted hold powers off");
}

static void test_long_press_fires_once(void)
{
    harness_t h;
    harness_init(&h);

    run_ticks(&h, true, 400);

    check(h.long_presses == 1 && h.saw_power_off, "long press emits power off exactly once while held");
}

/* A double tap whose second press is itself held is a long press of the
 * second tap, not a hold after a completed double tap: it powers off. */
static void test_second_tap_held_powers_off(void)
{
    harness_t h;
    harness_init(&h);

    tap(&h);
    run_ms(&h, true, 3600);
    run_ms(&h, false, 200);

    check(h.double_taps == 0, "a held second press is not a double tap");
    check(!h.saw_clear_bonds && h.saw_power_off, "a held second press powers off");
}

/* A bond clear uses up the gesture: the next plain hold powers off. */
static void test_hold_after_clear_powers_off(void)
{
    harness_t h;
    harness_init(&h);

    tap(&h);
    tap(&h);
    run_ms(&h, true, 3600);
    run_ms(&h, false, 200);
    check(h.saw_clear_bonds && !h.saw_power_off, "double-tap-then-hold cleared the bond");

    run_ms(&h, true, 3600);
    run_ms(&h, false, 200);
    check(h.saw_power_off, "the next plain hold powers off");
}

int main(void)
{
    test_tap_then_hold_powers_off();
    test_double_tap_then_hold_clears_bonds();
    test_plain_hold_powers_off();
    test_arm_expires_after_window();
    test_single_tap_disarms();
    test_press_just_past_window_powers_off();
    test_interrupted_hold_consumes_arm();
    test_long_press_fires_once();
    test_second_tap_held_powers_off();
    test_hold_after_clear_powers_off();

    if (failures) {
        printf("\n%d check(s) failed\n", failures);
        return 1;
    }
    printf("\nall button gesture checks passed\n");
    return 0;
}
