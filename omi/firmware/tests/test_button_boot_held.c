/*
 * End-to-end host unit test for production button.c boot-held handling:
 * drives button_init() and check_button_level() directly against button_fsm.c
 * with explicit GPIO/BLE/kernel hardware doubles.
 */
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define CHECK(cond)                                                                                                    \
    do {                                                                                                               \
        if (!(cond)) {                                                                                                 \
            fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);                                            \
            exit(1);                                                                                                   \
        }                                                                                                              \
    } while (0)

#define CONFIG_LOG_DEFAULT_LEVEL 0
#define FUNC_NORETURN
#define CLAMP(val, low, high) (((val) <= (low)) ? (low) : (((val) >= (high)) ? (high) : (val)))
#define BIT(n) (1U << (n))
#define LOG_PRINTK(...) ((void) 0)

#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/device.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/kernel.h>

static inline void sys_put_le32(uint32_t val, uint8_t dst[4])
{
    dst[0] = (uint8_t) (val & 0xFFU);
    dst[1] = (uint8_t) ((val >> 8) & 0xFFU);
    dst[2] = (uint8_t) ((val >> 16) & 0xFFU);
    dst[3] = (uint8_t) ((val >> 24) & 0xFFU);
}

struct k_work {
    void (*handler)(struct k_work *work);
};

struct k_work_delayable {
    struct k_work work;
    int64_t due_ms;
    bool scheduled;
};

#define K_WORK_DELAYABLE_DEFINE(name, fn)                                                                              \
    struct k_work_delayable name = {.work = {.handler = (fn)}, .due_ms = -1, .scheduled = false}

struct device z_stub_dev_gpio1 = {.name = "gpio1"};
struct device z_stub_dev_spi3 = {.name = "spi3"};
static struct device z_stub_dev_buttons = {.name = "buttons"};
#undef DEVICE_DT_GET
#define DEVICE_DT_GET(node) (&z_stub_dev_buttons)

int64_t z_stub_now_ms;

static struct bt_conn test_conn = {.id = 1, .mtu = 247, .subscribed = true, .refs = 0};
static struct bt_conn *active_conn = &test_conn;
static int sim_btn_pin;
static bool sim_charging;
static bool btn_configured_input;
static unsigned power_off_requests;
static unsigned work_reschedules;
static unsigned notify_count;
static uint8_t last_notify_code;

bool is_off;

static int k_work_schedule(struct k_work_delayable *dwork, k_timeout_t delay)
{
    dwork->due_ms = z_stub_now_ms + delay.ticks;
    dwork->scheduled = true;
    return 1;
}

static int k_work_reschedule(struct k_work_delayable *dwork, k_timeout_t delay)
{
    dwork->due_ms = z_stub_now_ms + delay.ticks;
    dwork->scheduled = true;
    work_reschedules++;
    return 1;
}

static int k_work_cancel_delayable(struct k_work_delayable *dwork)
{
    dwork->scheduled = false;
    dwork->due_ms = -1;
    return 0;
}

int gpio_pin_configure(const struct device *port, uint32_t pin, uint32_t flags)
{
    ARG_UNUSED(port);
    ARG_UNUSED(pin);
    ARG_UNUSED(flags);
    return 0;
}

int gpio_pin_configure_dt(const struct gpio_dt_spec *spec, uint32_t extra_flags)
{
    ARG_UNUSED(spec);
    if (extra_flags == GPIO_INPUT) {
        btn_configured_input = true;
    }
    return 0;
}

int gpio_pin_set_dt(const struct gpio_dt_spec *spec, int value)
{
    ARG_UNUSED(spec);
    ARG_UNUSED(value);
    return 0;
}

int gpio_pin_set_raw(const struct device *port, uint32_t pin, int value)
{
    ARG_UNUSED(port);
    ARG_UNUSED(pin);
    ARG_UNUSED(value);
    return 0;
}

int gpio_pin_get_dt(const struct gpio_dt_spec *spec)
{
    ARG_UNUSED(spec);
    CHECK(btn_configured_input);
    return sim_btn_pin;
}

int gpio_pin_interrupt_configure_dt(const struct gpio_dt_spec *spec, uint32_t flags)
{
    ARG_UNUSED(spec);
    ARG_UNUSED(flags);
    return 0;
}

void gpio_init_callback(struct gpio_callback *cb,
                        void (*handler)(const struct device *, struct gpio_callback *, uint32_t),
                        uint32_t pin_mask)
{
    cb->handler = handler;
    cb->pin_mask = pin_mask;
}

int gpio_add_callback(const struct device *port, struct gpio_callback *cb)
{
    ARG_UNUSED(port);
    ARG_UNUSED(cb);
    return 0;
}

int gpio_remove_callback(const struct device *port, struct gpio_callback *cb)
{
    ARG_UNUSED(port);
    ARG_UNUSED(cb);
    return 0;
}

int pm_device_runtime_get(const struct device *dev)
{
    ARG_UNUSED(dev);
    return 0;
}

int pm_device_runtime_put(const struct device *dev)
{
    ARG_UNUSED(dev);
    return 0;
}

static int bt_gatt_service_register(struct bt_gatt_service *svc)
{
    ARG_UNUSED(svc);
    return 0;
}

struct bt_conn *bt_conn_ref(struct bt_conn *conn)
{
    conn->refs++;
    return conn;
}

void bt_conn_unref(struct bt_conn *conn)
{
    CHECK(conn && conn->refs > 0);
    conn->refs--;
}

int bt_gatt_notify(struct bt_conn *conn, const struct bt_gatt_attr *attr, const void *data, uint16_t len)
{
    ARG_UNUSED(attr);
    CHECK(conn != NULL && data != NULL && len > 0);
    notify_count++;
    last_notify_code = ((const uint8_t *) data)[0];
    return 0;
}

ssize_t bt_gatt_attr_read(struct bt_conn *conn,
                          const struct bt_gatt_attr *attr,
                          void *buf,
                          uint16_t buf_len,
                          uint16_t offset,
                          const void *value,
                          size_t value_len)
{
    ARG_UNUSED(conn);
    ARG_UNUSED(attr);
    ARG_UNUSED(buf);
    ARG_UNUSED(buf_len);
    ARG_UNUSED(offset);
    ARG_UNUSED(value);
    ARG_UNUSED(value_len);
    return 0;
}

struct bt_conn *get_current_connection_ref(void)
{
    return active_conn ? bt_conn_ref(active_conn) : NULL;
}

bool transport_audio_streaming(struct bt_conn *conn)
{
    ARG_UNUSED(conn);
    return false;
}

void transport_request_power_off(void)
{
    power_off_requests++;
}

int transport_off(void)
{
    return 0;
}

uint32_t mic_capture_frame(void)
{
    return 0;
}

void mic_off(void) {}
void led_off(void) {}
void lsm6dsl_time_prepare_for_system_off(void) {}
void lsm6dsl_power_off(void) {}
void watchdog_feed(void) {}
int watchdog_deinit(void)
{
    return 0;
}
void omi_wdog_supervisor_shutdown_bypass(bool bypass)
{
    ARG_UNUSED(bypass);
}
void battery_prepare_system_off(void) {}
bool battery_charging_active(void)
{
    return sim_charging;
}
bool battery_power_present(void)
{
    return sim_charging;
}
int dock_wake_enter_system_off(bool button_still_held)
{
    ARG_UNUSED(button_still_held);
    return 0;
}
void sys_poweroff(void) {}
void sys_reboot(int type)
{
    ARG_UNUSED(type);
}
void sd_begin_shutdown(void) {}
bool is_sd_on(void)
{
    return false;
}
int app_sd_off(void)
{
    return 0;
}

/* Compile production button.c verbatim against the doubles above. */
/* ---- Issue #25872: doubles for the button events service and the power-off
 * hold. Events reach the test through BUTTON_EVENTS_NOTIFY, so the
 * bt_gatt_notify() stub above and its 23BA7925 counts stay exactly as on main. */
#define CONFIG_OMI_ENABLE_HAPTIC 1
static unsigned haptic_ticks;
static uint32_t last_haptic_ms;
void play_haptic_milli(uint32_t duration)
{
    haptic_ticks++;
    last_haptic_ms = duration;
}
void haptic_off(void) {}

static uint16_t stub_power_off_hold_ms = 3000;
uint16_t app_settings_get_power_off_hold_ms(void)
{
    return stub_power_off_hold_ms;
}

struct recorded_event {
    uint8_t code;
    uint16_t seq;
    uint32_t uptime_ms;
    int64_t at_ms;
};
static struct recorded_event event_log[256];
static unsigned event_count;
static unsigned event_notify_calls; /* includes failed attempts */
static unsigned power_off_events_before_request;
/* Errors for the next attempts, in order; _forever repeats errs[0]. */
static int event_notify_errs[16];
static unsigned event_notify_err_count;
static unsigned event_notify_err_next;
static bool event_notify_fail_forever;

static int test_events_notify(struct bt_conn *conn, const struct bt_gatt_attr *attr, const void *data, uint16_t len);
#define BUTTON_EVENTS_NOTIFY test_events_notify

#include "../omi/src/lib/core/button.c"

static int test_events_notify(struct bt_conn *conn, const struct bt_gatt_attr *attr, const void *data, uint16_t len)
{
    const uint8_t *p = data;
    CHECK(conn != NULL && attr == BUTTON_EVENTS_CHRC_ATTR);
    CHECK(len == 8 && p[1] == 0);
    event_notify_calls++;
    if (event_notify_fail_forever) {
        return event_notify_errs[0];
    }
    if (event_notify_err_next < event_notify_err_count) {
        return event_notify_errs[event_notify_err_next++];
    }
    if (p[0] == 6 && power_off_requests == 0) {
        power_off_events_before_request++;
    }
    if (event_count < sizeof(event_log) / sizeof(event_log[0])) {
        event_log[event_count] = (struct recorded_event){
            .code = p[0],
            .seq = (uint16_t) (p[2] | (p[3] << 8)),
            .uptime_ms = (uint32_t) p[4] | ((uint32_t) p[5] << 8) | ((uint32_t) p[6] << 16) | ((uint32_t) p[7] << 24),
            .at_ms = z_stub_now_ms,
        };
    }
    event_count++;
    return 0;
}

static void reset_events(void)
{
    event_count = 0;
    event_notify_calls = 0;
    power_off_events_before_request = 0;
    event_notify_err_count = 0;
    event_notify_err_next = 0;
    event_notify_fail_forever = false;
    memset(event_log, 0, sizeof(event_log));
    haptic_ticks = 0;
    last_haptic_ms = 0;
    stub_power_off_hold_ms = 3000;
    atomic_clear(&button_events_subscribed);
    button_event_seq = 0;
    button_power_off_announced = false;
    button_events_last_level = false;
    button_events_press_start_ms = 0;
    button_events_hold_ticked = false;
}

static void reset_env(int initial_pin, bool charging)
{
    atomic_clear(&button_initialized);
    atomic_clear(&was_pressed);
    atomic_clear(&waiting_frames);
    memset(taps, 0, sizeof(taps));
    current_button_state = IDLE;
    final_button_state[0] = 0;
    final_button_state[1] = 0;
    btn_configured_input = false;
    sim_btn_pin = initial_pin;
    sim_charging = charging;
    z_stub_now_ms = 0;
    power_off_requests = 0;
    work_reschedules = 0;
    notify_count = 0;
    last_notify_code = 0;
    button_work.scheduled = false;
    button_work.due_ms = -1;
    tap_work.scheduled = false;
    tap_work.due_ms = -1;
    test_conn.refs = 0;
}

static void step_poll(int64_t advance_ms)
{
    z_stub_now_ms += advance_ms;
    button_work.scheduled = false;
    check_button_level(&button_work.work);
    if (tap_work.scheduled && tap_work.due_ms <= z_stub_now_ms) {
        tap_work.scheduled = false;
        service_taps(&tap_work.work);
    }
}

static void test_init_states_pressed_vs_released(void)
{
    /* Pin reading pressed at init -> FSM starts in OMI_BTN_WAIT_RELEASE. */
    reset_env(1, false);
    CHECK(button_init() == 0);
    CHECK(btn_configured_input);
    CHECK(button_gesture_fsm.state == OMI_BTN_WAIT_RELEASE);

    /* Pin reading released at init -> FSM starts in OMI_BTN_IDLE. */
    reset_env(0, false);
    CHECK(button_init() == 0);
    CHECK(btn_configured_input);
    CHECK(button_gesture_fsm.state == OMI_BTN_IDLE);
}

static void test_jammed_boot_hold_then_release_and_gestures(bool on_charger)
{
    reset_env(1, on_charger);
    CHECK(button_init() == 0);
    CHECK(button_gesture_fsm.state == OMI_BTN_WAIT_RELEASE);

    /* Feed jammed pressed button through check_button_level() for 12 s (4x LONG_PRESS_TIME). */
    for (int i = 0; i < 300; i++) {
        step_poll(BUTTON_CHECK_INTERVAL);
        CHECK(button_gesture_fsm.state == OMI_BTN_WAIT_RELEASE);
        CHECK(notify_count == 0);
        CHECK(power_off_requests == 0);
        CHECK(button_work.scheduled);
    }
    CHECK(work_reschedules == 300);

    /* First release returns to IDLE with no event and no power-off request. */
    sim_btn_pin = 0;
    step_poll(BUTTON_CHECK_INTERVAL);
    CHECK(button_gesture_fsm.state == OMI_BTN_IDLE);
    CHECK(notify_count == 0);
    CHECK(power_off_requests == 0);

    /* Stay released for 1 s: still no spurious tap or release event. */
    for (int i = 0; i < 25; i++) {
        step_poll(BUTTON_CHECK_INTERVAL);
    }
    CHECK(notify_count == 0);
    CHECK(power_off_requests == 0);

    /* Gesture 1: single tap (80 ms press, then 600 ms double-tap window expires). */
    sim_btn_pin = 1;
    step_poll(BUTTON_CHECK_INTERVAL);
    step_poll(BUTTON_CHECK_INTERVAL);
    sim_btn_pin = 0;
    for (int i = 0; i < 16; i++) {
        step_poll(BUTTON_CHECK_INTERVAL);
    }
    CHECK(notify_count == 1);
    CHECK(last_notify_code == SINGLE_TAP);
    CHECK(power_off_requests == 0);

    /* Gesture 2: double tap (80 ms press, 400 ms gap, 80 ms press, release). */
    sim_btn_pin = 1;
    step_poll(BUTTON_CHECK_INTERVAL);
    step_poll(BUTTON_CHECK_INTERVAL);
    sim_btn_pin = 0;
    for (int i = 0; i < 10; i++) {
        step_poll(BUTTON_CHECK_INTERVAL);
    }
    sim_btn_pin = 1;
    step_poll(BUTTON_CHECK_INTERVAL);
    step_poll(BUTTON_CHECK_INTERVAL);
    sim_btn_pin = 0;
    step_poll(BUTTON_CHECK_INTERVAL);
    CHECK(notify_count == 2);
    CHECK(last_notify_code == DOUBLE_TAP);
    CHECK(power_off_requests == 0);

    /* Gesture 3: medium hold (480 ms >= TAP_THRESHOLD) emits BUTTON_RELEASE on release. */
    sim_btn_pin = 1;
    for (int i = 0; i < 12; i++) {
        step_poll(BUTTON_CHECK_INTERVAL);
    }
    CHECK(notify_count == 2);
    sim_btn_pin = 0;
    step_poll(BUTTON_CHECK_INTERVAL);
    CHECK(notify_count == 3);
    CHECK(last_notify_code == BUTTON_RELEASE);
    CHECK(get_current_button_state() == GRACE);
    CHECK(power_off_requests == 0);

    /* Gesture 4: 3000 ms long press triggers transport_request_power_off() and stops rescheduling. */
    sim_btn_pin = 1;
    step_poll(BUTTON_CHECK_INTERVAL); /* t_enter */
    for (int i = 0; i < 74; i++) {
        step_poll(BUTTON_CHECK_INTERVAL); /* +2960 ms */
        CHECK(power_off_requests == 0);
    }
    step_poll(BUTTON_CHECK_INTERVAL); /* +3000 ms */
    CHECK(power_off_requests == 1);
    CHECK(!button_work.scheduled);
    CHECK(test_conn.refs == 0);
}

static void test_released_at_boot_long_press_works_immediately(void)
{
    reset_env(0, false);
    CHECK(button_init() == 0);
    CHECK(button_gesture_fsm.state == OMI_BTN_IDLE);

    sim_btn_pin = 1;
    step_poll(BUTTON_CHECK_INTERVAL);
    for (int i = 0; i < 74; i++) {
        step_poll(BUTTON_CHECK_INTERVAL);
        CHECK(power_off_requests == 0);
    }
    step_poll(BUTTON_CHECK_INTERVAL);
    CHECK(power_off_requests == 1);
    CHECK(test_conn.refs == 0);
}

/* ---- Issue #25872: button events service and the configurable power-off hold ---- */

static unsigned count_events(uint8_t code)
{
    unsigned n = 0;
    for (unsigned i = 0; i < event_count && i < sizeof(event_log) / sizeof(event_log[0]); i++) {
        n += event_log[i].code == code;
    }
    return n;
}

static void subscribe_events(void)
{
    button_events_ccc_changed(NULL, BT_GATT_CCC_NOTIFY);
}

static void check_events(const uint8_t *codes, unsigned n)
{
    if (event_count != n) {
        printf("expected %u events, got %u:", n, event_count);
        for (unsigned i = 0; i < event_count; i++) {
            printf(" %u", event_log[i].code);
        }
        printf("\n");
    }
    CHECK(event_count == n);
    for (unsigned i = 0; i < n; i++) {
        CHECK(event_log[i].code == codes[i]);
        /* Stamped when generated: at or before delivery, within the retry budget. */
        CHECK(event_log[i].uptime_ms <= (uint32_t) event_log[i].at_ms);
        CHECK((uint32_t) event_log[i].at_ms - event_log[i].uptime_ms <= BUTTON_POWER_OFF_EVENT_BUDGET_MS);
        if (i > 0) {
            CHECK(event_log[i].seq == (uint16_t) (event_log[i - 1].seq + 1));
            CHECK(event_log[i].uptime_ms >= event_log[i - 1].uptime_ms);
        }
    }
}
#define CHECK_EVENTS(...)                                                                                              \
    do {                                                                                                               \
        const uint8_t expected_[] = {__VA_ARGS__};                                                                     \
        check_events(expected_, sizeof(expected_));                                                                    \
    } while (0)

static void poll_ms(int64_t ms)
{
    for (int64_t t = 0; t < ms; t += BUTTON_CHECK_INTERVAL) {
        step_poll(BUTTON_CHECK_INTERVAL);
    }
}

/* Idle with the button up long enough for the init state to settle. */
static void start_released(void)
{
    reset_env(0, false);
    reset_events();
    CHECK(button_init() == 0);
    poll_ms(200);
}

/* Press and hold from idle; returns ms from the poll that saw the press to
 * the poll that requested power-off, or -1 if none within limit_ms. */
static int64_t hold_until_power_off(int64_t limit_ms)
{
    sim_btn_pin = 1;
    step_poll(BUTTON_CHECK_INTERVAL);
    int64_t pressed_at = z_stub_now_ms;
    while (power_off_requests == 0 && z_stub_now_ms - pressed_at < limit_ms) {
        step_poll(BUTTON_CHECK_INTERVAL);
    }
    return power_off_requests ? z_stub_now_ms - pressed_at : -1;
}

/* Review #1: with an events client subscribed, 23BA7925 is exactly as on main
 * (one 1 per tap, one gesture 5 for a hold, nothing for a press); the raw
 * edges go only to the events service. */
static void test_legacy_characteristic_unchanged_with_events(void)
{
    start_released();
    subscribe_events();

    sim_btn_pin = 1;
    poll_ms(80);
    sim_btn_pin = 0;
    poll_ms(800);
    CHECK(notify_count == 1);
    CHECK(last_notify_code == SINGLE_TAP);
    CHECK_EVENTS(BUTTON_EVENT_PRESS, BUTTON_EVENT_RELEASE);

    sim_btn_pin = 1;
    poll_ms(1000);
    CHECK(notify_count == 1);
    sim_btn_pin = 0;
    step_poll(BUTTON_CHECK_INTERVAL);
    CHECK(notify_count == 2);
    CHECK(last_notify_code == BUTTON_RELEASE);
    CHECK_EVENTS(BUTTON_EVENT_PRESS, BUTTON_EVENT_RELEASE, BUTTON_EVENT_PRESS, BUTTON_EVENT_RELEASE);
    CHECK(test_conn.refs == 0);
}

/* Review (Dec 18): gesture timing comes from the GPIO sample, not from after the
 * event notify. A 298 ms tap whose release notify needs two retries (4 ms of
 * sleeps) must still be a single tap on 23BA7925, exactly like the same tap with
 * no retries, and the release event carries the sample time. */
static void run_tap_near_threshold(bool release_retries, uint32_t *release_uptime, int64_t *release_sample)
{
    start_released();
    subscribe_events();
    sim_btn_pin = 1;
    step_poll(BUTTON_CHECK_INTERVAL);
    if (release_retries) {
        event_notify_errs[0] = -ENOMEM;
        event_notify_errs[1] = -ENOMEM;
        event_notify_err_count = 2;
    }
    sim_btn_pin = 0;
    *release_sample = z_stub_now_ms + TAP_THRESHOLD - 2;
    step_poll(TAP_THRESHOLD - 2);
    poll_ms(800);
    CHECK(notify_count == 1);
    CHECK(last_notify_code == SINGLE_TAP);
    CHECK_EVENTS(BUTTON_EVENT_PRESS, BUTTON_EVENT_RELEASE);
    *release_uptime = event_log[1].uptime_ms;
    CHECK(test_conn.refs == 0);
}

static void test_notify_retry_does_not_shift_gesture_timing(void)
{
    uint32_t uptime_clean, uptime_retry;
    int64_t sample_clean, sample_retry;
    run_tap_near_threshold(false, &uptime_clean, &sample_clean);
    CHECK(event_notify_calls == 2);
    run_tap_near_threshold(true, &uptime_retry, &sample_retry);
    CHECK(event_notify_calls == 4);
    CHECK(uptime_clean == (uint32_t) sample_clean);
    CHECK(uptime_retry == (uint32_t) sample_retry);
}

/* 6 is queued before the power-off request, only on the events service, and
 * nothing follows it. */
static void test_power_off_pending_precedes_request(void)
{
    start_released();
    subscribe_events();
    CHECK(hold_until_power_off(20000) == 3000);
    CHECK(power_off_requests == 1);
    CHECK(power_off_events_before_request == 1);
    CHECK_EVENTS(BUTTON_EVENT_PRESS, BUTTON_EVENT_POWER_OFF_PENDING);
    CHECK(notify_count == 0);
    CHECK(!button_work.scheduled);
    CHECK(button_event_send(BUTTON_EVENT_RELEASE, BUTTON_EDGE_EVENT_BUDGET_MS) == -ECANCELED);
    CHECK(event_count == 2);
    CHECK(test_conn.refs == 0);
}

static void check_power_off_at(uint16_t hold, int64_t expected_ms)
{
    start_released();
    stub_power_off_hold_ms = hold;
    int64_t got = hold_until_power_off(20000);
    if (got != expected_ms) {
        printf("hold %u: powered off at %lld ms, expected %lld ms\n", hold, (long long) got, (long long) expected_ms);
    }
    CHECK(got == expected_ms);
    CHECK(power_off_requests == 1);
}

/* Allowed holds, including the exact bounds, through the state machine. */
static void test_power_off_hold_boundaries(void)
{
    check_power_off_at(2000, 2000);
    check_power_off_at(3000, 3000);
    check_power_off_at(5000, 5000);
    check_power_off_at(9000, 9000);
    check_power_off_at(0, FORCED_POWER_OFF_TIME);
    /* Nothing pushes the power-off past the 10 s fallback. */
    check_power_off_at(60000, FORCED_POWER_OFF_TIME);
}

/* Review #2: the hold is latched for the press; a write mid-press applies to
 * the next press, and a write while idle to the very next press. */
static void test_hold_latched_per_press(void)
{
    start_released();
    stub_power_off_hold_ms = 0;
    sim_btn_pin = 1;
    step_poll(BUTTON_CHECK_INTERVAL);
    int64_t pressed_at = z_stub_now_ms;
    poll_ms(4000);
    stub_power_off_hold_ms = 3000; /* written 4 s into the press */
    while (power_off_requests == 0 && z_stub_now_ms - pressed_at < FORCED_POWER_OFF_TIME) {
        step_poll(BUTTON_CHECK_INTERVAL);
    }
    CHECK(power_off_requests == 1);
    CHECK(z_stub_now_ms - pressed_at == FORCED_POWER_OFF_TIME);

    start_released();
    stub_power_off_hold_ms = 5000;
    sim_btn_pin = 1;
    poll_ms(4000);
    stub_power_off_hold_ms = 3000; /* written mid-press, then released */
    sim_btn_pin = 0;
    poll_ms(1000);
    CHECK(power_off_requests == 0);
    CHECK(hold_until_power_off(20000) == 3000);

    start_released();
    stub_power_off_hold_ms = 6000; /* written while idle */
    CHECK(hold_until_power_off(20000) == 6000);
}

/* Review #3: no connection, not subscribed, transient failures within the
 * budget, an exhausted budget (the sequence shows the gap), a hard error, and
 * a link that drops during the retries. */
static void test_event_delivery_conditions(void)
{
    start_released();
    CHECK(button_event_send(BUTTON_EVENT_PRESS, BUTTON_EDGE_EVENT_BUDGET_MS) == -EACCES);
    CHECK(event_notify_calls == 0);
    CHECK(button_event_seq == 1);
    CHECK(notify_count == 0); /* never on 23BA7925 */

    subscribe_events();
    active_conn = NULL;
    CHECK(button_event_send(BUTTON_EVENT_PRESS, BUTTON_EDGE_EVENT_BUDGET_MS) == -ENOTCONN);
    CHECK(event_notify_calls == 0);
    active_conn = &test_conn;

    event_notify_errs[0] = -ENOMEM;
    event_notify_err_count = 1;
    event_notify_err_next = 0;
    CHECK(button_event_send(BUTTON_EVENT_PRESS, BUTTON_EDGE_EVENT_BUDGET_MS) == 0);
    CHECK(event_notify_calls == 2);
    CHECK(event_count == 1 && event_log[0].seq == 3);

    event_notify_errs[0] = -EAGAIN;
    event_notify_fail_forever = true;
    int64_t start = z_stub_now_ms;
    CHECK(button_event_send(BUTTON_EVENT_RELEASE, BUTTON_EDGE_EVENT_BUDGET_MS) == -EAGAIN);
    CHECK(z_stub_now_ms - start <= BUTTON_EDGE_EVENT_BUDGET_MS);
    CHECK(event_notify_calls == 2 + 1 + BUTTON_EDGE_EVENT_BUDGET_MS / BUTTON_EVENT_RETRY_MS);
    event_notify_fail_forever = false;
    event_notify_err_count = 0;
    CHECK(button_event_send(BUTTON_EVENT_PRESS, BUTTON_EDGE_EVENT_BUDGET_MS) == 0);
    CHECK(event_count == 2 && event_log[1].seq == 5); /* seq 4 was lost: a visible gap */

    unsigned calls = event_notify_calls;
    event_notify_errs[0] = -EINVAL;
    event_notify_err_count = 1;
    event_notify_err_next = 0;
    CHECK(button_event_send(BUTTON_EVENT_PRESS, BUTTON_EDGE_EVENT_BUDGET_MS) == -EINVAL);
    CHECK(event_notify_calls == calls + 1);

    calls = event_notify_calls;
    event_notify_errs[0] = -EAGAIN;
    event_notify_errs[1] = -ENOTCONN;
    event_notify_err_count = 2;
    event_notify_err_next = 0;
    CHECK(button_event_send(BUTTON_EVENT_PRESS, BUTTON_EDGE_EVENT_BUDGET_MS) == -ENOTCONN);
    CHECK(event_notify_calls == calls + 2);
    CHECK(test_conn.refs == 0);

    /* Unsubscribing stops delivery. */
    button_events_ccc_changed(NULL, 0);
    calls = event_notify_calls;
    CHECK(button_event_send(BUTTON_EVENT_PRESS, BUTTON_EDGE_EVENT_BUDGET_MS) == -EACCES);
    CHECK(event_notify_calls == calls);
}

/* 6 gets a bounded budget: a persistently busy link delays the power-off
 * request by at most BUTTON_POWER_OFF_EVENT_BUDGET_MS, and the request still
 * happens; a transient failure inside the budget still delivers 6. */
static void test_power_off_event_budget(void)
{
    start_released();
    subscribe_events();
    sim_btn_pin = 1;
    step_poll(BUTTON_CHECK_INTERVAL);
    poll_ms(2960); /* one poll before the 3 s hold */
    CHECK(power_off_requests == 0);
    event_notify_errs[0] = -ENOBUFS;
    event_notify_fail_forever = true;
    int64_t before = z_stub_now_ms + BUTTON_CHECK_INTERVAL;
    step_poll(BUTTON_CHECK_INTERVAL);
    CHECK(power_off_requests == 1);
    CHECK(z_stub_now_ms - before <= BUTTON_POWER_OFF_EVENT_BUDGET_MS);
    CHECK(count_events(BUTTON_EVENT_POWER_OFF_PENDING) == 0);

    start_released();
    subscribe_events();
    sim_btn_pin = 1;
    step_poll(BUTTON_CHECK_INTERVAL);
    poll_ms(2960);
    for (unsigned i = 0; i < 5; i++) {
        event_notify_errs[i] = -EBUSY;
    }
    event_notify_err_count = 5;
    event_notify_err_next = 0;
    step_poll(BUTTON_CHECK_INTERVAL);
    CHECK(power_off_requests == 1);
    CHECK(power_off_events_before_request == 1);
    CHECK_EVENTS(BUTTON_EVENT_PRESS, BUTTON_EVENT_POWER_OFF_PENDING);
}

/* D6: contact bounce. Bursts of 1-20 ms toggling every 1 ms after the press
 * and after the release, sampled by the real 40 ms poll at every phase, give
 * exactly one 4 and one 5 and the same single tap on 23BA7925. */
static int bounce_level(int64_t t, int64_t press_at, int64_t release_at, int64_t burst_ms)
{
    if (t < press_at) {
        return 0;
    }
    if (t < press_at + burst_ms) {
        return ((t - press_at) % 2) == 0;
    }
    if (t < release_at) {
        return 1;
    }
    if (t < release_at + burst_ms) {
        return ((t - release_at) % 2) != 0;
    }
    return 0;
}

static void test_bounce_never_adds_edges(void)
{
    for (int64_t press_ms = 120; press_ms <= 1200; press_ms += 1080) {
        for (int64_t burst = 1; burst <= 20; burst++) {
            for (int64_t phase = 0; phase < BUTTON_CHECK_INTERVAL; phase++) {
                start_released();
                subscribe_events();
                int64_t press_at = z_stub_now_ms + 400 + phase;
                int64_t release_at = press_at + press_ms;
                for (int i = 0; i < 80; i++) {
                    sim_btn_pin = bounce_level(z_stub_now_ms + BUTTON_CHECK_INTERVAL, press_at, release_at, burst);
                    step_poll(BUTTON_CHECK_INTERVAL);
                }
                if (event_count != 2 || count_events(BUTTON_EVENT_PRESS) != 1) {
                    printf("bounce: press %lld ms, burst %lld ms, phase %lld ms\n",
                           (long long) press_ms,
                           (long long) burst,
                           (long long) phase);
                }
                CHECK_EVENTS(BUTTON_EVENT_PRESS, BUTTON_EVENT_RELEASE);
                CHECK(notify_count == 1);
                CHECK(last_notify_code == (press_ms < TAP_THRESHOLD ? SINGLE_TAP : BUTTON_RELEASE));
                CHECK(power_off_requests == 0);
            }
        }
    }
}

/* Review #5: one tick at 3 s when a longer or disabled hold means no power-off yet. */
static void test_hold_haptic_tick(void)
{
    start_released();
    stub_power_off_hold_ms = 5000;
    sim_btn_pin = 1;
    step_poll(BUTTON_CHECK_INTERVAL);
    poll_ms(2960);
    CHECK(haptic_ticks == 0);
    step_poll(BUTTON_CHECK_INTERVAL);
    CHECK(haptic_ticks == 1 && last_haptic_ms == BUTTON_HOLD_TICK_HAPTIC_MS);
    poll_ms(1960);
    CHECK(haptic_ticks == 1 && power_off_requests == 0);
    step_poll(BUTTON_CHECK_INTERVAL);
    CHECK(power_off_requests == 1);

    start_released();
    CHECK(hold_until_power_off(20000) == 3000);
    CHECK(haptic_ticks == 0);

    start_released();
    stub_power_off_hold_ms = 0;
    CHECK(hold_until_power_off(20000) == FORCED_POWER_OFF_TIME);
    CHECK(haptic_ticks == 1);

    /* Taps never tick. */
    start_released();
    stub_power_off_hold_ms = 9000;
    sim_btn_pin = 1;
    poll_ms(120);
    sim_btn_pin = 0;
    poll_ms(1000);
    CHECK(haptic_ticks == 0);
}

/* The power-on press held since boot is not a gesture: no events, no tick,
 * and its release is not reported. */
static void test_boot_held_press_has_no_events(void)
{
    reset_env(1, false);
    reset_events();
    stub_power_off_hold_ms = 5000;
    CHECK(button_init() == 0);
    subscribe_events();
    poll_ms(6000);
    sim_btn_pin = 0;
    poll_ms(400);
    CHECK(event_count == 0 && haptic_ticks == 0 && power_off_requests == 0);
    sim_btn_pin = 1;
    poll_ms(120);
    sim_btn_pin = 0;
    poll_ms(800);
    CHECK_EVENTS(BUTTON_EVENT_PRESS, BUTTON_EVENT_RELEASE);
}

int main(void)
{
    test_init_states_pressed_vs_released();
    test_jammed_boot_hold_then_release_and_gestures(false);
    test_jammed_boot_hold_then_release_and_gestures(true);
    test_released_at_boot_long_press_works_immediately();
    test_legacy_characteristic_unchanged_with_events();
    test_notify_retry_does_not_shift_gesture_timing();
    test_power_off_pending_precedes_request();
    test_power_off_hold_boundaries();
    test_hold_latched_per_press();
    test_event_delivery_conditions();
    test_power_off_event_budget();
    test_bounce_never_adds_edges();
    test_hold_haptic_tick();
    test_boot_held_press_has_no_events();
    puts("button.c boot-held init, jammed hold (off/on charger), release and post-release gestures passed");
    puts("button events (#25872): legacy 23BA7925 unchanged, power-off pending, hold boundaries and latch, "
         "delivery, 6 budget, bounce and hold tick passed");
    return 0;
}
