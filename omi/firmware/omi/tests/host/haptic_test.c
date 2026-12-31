/* From the repository root, compile this file with -Iomi/firmware/omi/tests/stubs
 * -Iomi/firmware/tests/button_stubs. Exercise the actual driver and GATT handler. */
#include <stdio.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>

#undef LOG_ERR
#define LOG_ERR(...) ((void) 0)
#define BT_GATT_ERR(err) (-EINVAL)
#define GPIO_OUTPUT_INACTIVE (GPIO_OUTPUT | 4)
#define gpio_is_ready_dt(pin) true
#define bt_gatt_service_register(svc) ((void) (svc), 0)

int64_t z_stub_now_ms;
struct device z_stub_dev_gpio1;
static bool motor, fail_configure, fail_on, fail_schedule, configured_inactive;
static int64_t work_at, timer_at;
static int off_writes, fail_off;

int gpio_pin_configure_dt(const struct gpio_dt_spec *pin, uint32_t flags)
{
    if (fail_configure) {
        return -EIO;
    }
    if (flags == GPIO_OUTPUT_INACTIVE) {
        configured_inactive = true;
        motor = false;
    }
    return 0;
}

int gpio_pin_set_dt(const struct gpio_dt_spec *pin, int value)
{
    if (!value) {
        off_writes++;
        if (fail_off) {
            fail_off--;
            return -EIO;
        }
    }
    motor = value; // An error may be reported after the pin changed.
    return value && fail_on ? -EIO : 0;
}

struct k_work {
    int unused;
};
struct k_work_delayable {
    void (*handler)(struct k_work *);
};
struct k_timer {
    void (*expiry)(struct k_timer *);
};
static struct k_timer *armed_timer;
#define K_TIMER_DEFINE(name, fn, stop) struct k_timer name = {fn}
#define k_timer_start(timer, delay, period) (armed_timer = (timer), timer_at = z_stub_now_ms + (delay).ticks)
#define k_timer_stop(timer) (timer_at = 0)
#define k_work_init_delayable(item, fn) ((item)->handler = (fn))
#define k_work_cancel_delayable(item) (work_at = 0)
#define k_work_schedule(item, delay) schedule(delay)
#define k_work_reschedule(item, delay) schedule(delay)

static int schedule(k_timeout_t delay)
{
    work_at = fail_schedule ? 0 : z_stub_now_ms + delay.ticks;
    return fail_schedule ? -EIO : 1;
}

#include "../../src/haptic.c"

static int failures;
static void check(bool ok, const char *name)
{
    printf("%s %s\n", ok ? "PASS" : "FAIL", name);
    failures += !ok;
}

static void advance(int ms, bool run_work)
{
    while (ms-- > 0) {
        z_stub_now_ms++;
        if (timer_at && timer_at <= z_stub_now_ms) {
            timer_at = 0;
            armed_timer->expiry(armed_timer);
        }
        if (run_work && work_at && work_at <= z_stub_now_ms) {
            work_at = 0;
            haptic_off_work.handler(NULL);
        }
    }
}

static void ble(uint8_t value)
{
    haptic_write_handler(NULL, NULL, &value, 1, 0, 0);
}

int main(void)
{
    motor = true;
    fail_configure = true;
    check(haptic_init() < 0 && !motor, "failed init drives low");
    fail_configure = false;
    motor = true;
    check(haptic_init() == 0 && configured_inactive && !motor, "init configures inactive");
    const int pulses[] = {100, 300, 500};
    for (size_t i = 0; i < ARRAY_SIZE(pulses); ++i) {
        ble(i + 1);
        advance(pulses[i] - 1, true);
        bool on = motor;
        advance(1, true);
        check(on && !motor, "BLE pulse ends on time");
    }

    ble(1);
    advance(100, false);
    ble(3);
    haptic_off_work.handler(NULL); // Already queued when the new pulse was accepted.
    bool still_on = motor;
    advance(500, true);
    check(still_on && !motor, "stale work cannot truncate a new pulse");

    advance(61000, true);
    int total = 0;
    for (int i = 0; i < 1200; ++i) {
        ble(3);
        for (int j = 0; j < 50; ++j) {
            total += motor;
            advance(1, true);
        }
    }
    printf("ON during 60000 ms spam: %d ms\n", total);
    check(total == 5000 && !motor, "continuous retriggers capped");
    advance(61000, true);
    play_haptic_milli(UINT32_MAX);
    advance(4999, true);
    bool full = motor;
    advance(1, true);
    check(full && !motor, "single request capped at 5000 ms");
    advance(55000, true);
    ble(1);
    check(!motor, "no double burst across minute boundary");
    advance(61000, true);
    ble(3);
    advance(20, true);
    fail_schedule = true;
    int before = off_writes;
    ble(2);
    check(!motor && off_writes > before, "schedule failure forces immediate OFF");
    fail_schedule = false;
    play_haptic_milli(0);
    ble(1);
    bool restarted = motor;
    advance(100, true);
    check(restarted && !motor, "stop and restart");
    advance(61000, true);
    for (int i = 0; i < 9; ++i) {
        ble(3);
        advance(700, true);
    }
    ble(2);
    advance(500, true);
    ble(3);
    advance(199, true);
    bool partial = motor;
    advance(1, true);
    check(partial && !motor, "separate bursts clamp final pulse to 200 ms");
    advance(61000, true);
    ble(3);
    advance(5000, false);
    check(!motor, "cutoff survives stalled workqueue");
    advance(61000, true);
    fail_on = true;
    ble(2);
    check(!motor, "failed ON forces immediate OFF");
    fail_on = false;
    play_haptic_milli(0);
    ble(2);
    fail_off = 1;
    play_haptic_milli(0);
    check(!motor, "failed OFF retries immediately");
    haptic_off();
    ble(3);
    check(!motor, "shutdown blocks late BLE");
    advance(61000, true);
    haptic_init();
    ble(3);
    fail_off = 2;
    fail_configure = true;
    play_haptic_milli(0);
    fail_configure = false;
    advance(100, false);
    bool recovered = !motor;
    ble(2);
    check(recovered && !motor, "persistent OFF error retries by timer and inhibits starts");
    return failures != 0;
}
