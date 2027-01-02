/*
 * Host test for button.c tap delivery under BLE TX congestion (issue #28618).
 * A single tap must survive transient bt_gatt_notify() failures the way a
 * double tap does, keep its own payload and connection, and be submitted in
 * gesture order. A double tap waiting for its audio frame must keep its marker
 * when it can, must not hold later single taps, and must not go out together
 * with a newer double. Production button.c is compiled verbatim against the
 * doubles below, which mirror test_button_boot_held.c with a scripted
 * bt_gatt_notify() and a recorded LOG_WRN and LOG_ERR.
 */
#include <errno.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static char case_failure[200];

/* A failed CHECK ends the current case; reset_env() gives the next case fresh doubles. */
#define CHECK(cond)                                                                                                    \
    do {                                                                                                               \
        if (!(cond)) {                                                                                                 \
            snprintf(case_failure, sizeof(case_failure), "%s:%d: %s", __FILE__, __LINE__, #cond);                      \
            return;                                                                                                    \
        }                                                                                                              \
    } while (0)

/* Doubles stop the run on a state no correct caller can reach (e.g. releasing a connection twice). */
#define REQUIRE(cond)                                                                                                  \
    do {                                                                                                               \
        if (!(cond)) {                                                                                                 \
            printf("ABORT %s:%d: %s\n", __FILE__, __LINE__, #cond);                                                    \
            exit(2);                                                                                                   \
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
#include <zephyr/logging/log.h>

/* Record warnings so a case can assert that a dropped tap is logged. */
static unsigned warn_count;
static char last_warn[128];
static void record_warn(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
static void record_warn(const char *fmt, ...)
{
    va_list args;
    va_start(args, fmt);
    vsnprintf(last_warn, sizeof(last_warn), fmt, args);
    va_end(args);
    warn_count++;
}
#undef LOG_WRN
#define LOG_WRN(...) record_warn(__VA_ARGS__)

/* Record errors the same way, so a case can assert that a refused tap is logged. */
static unsigned err_count;
static char last_err[128];
static void record_err(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
static void record_err(const char *fmt, ...)
{
    va_list args;
    va_start(args, fmt);
    vsnprintf(last_err, sizeof(last_err), fmt, args);
    va_end(args);
    err_count++;
}
#undef LOG_ERR
#define LOG_ERR(...) record_err(__VA_ARGS__)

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
static struct bt_conn other_conn = {.id = 2, .mtu = 247, .subscribed = true, .refs = 0};
static struct bt_conn *active_conn = &test_conn;
static bool sim_streaming;
static uint32_t sim_frame;

bool is_off;

/* As in Zephyr: schedule leaves an already scheduled item alone; reschedule moves it. */
static int k_work_schedule(struct k_work_delayable *dwork, k_timeout_t delay)
{
    if (dwork->scheduled) {
        return 0;
    }
    dwork->due_ms = z_stub_now_ms + delay.ticks;
    dwork->scheduled = true;
    return 1;
}

static int k_work_reschedule(struct k_work_delayable *dwork, k_timeout_t delay)
{
    dwork->due_ms = z_stub_now_ms + delay.ticks;
    dwork->scheduled = true;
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
    ARG_UNUSED(extra_flags);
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
    return 0;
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
    REQUIRE(conn && conn->refs > 0);
    conn->refs--;
}

/* bt_gatt_notify() returns the scripted codes in call order (0 = sent), then notify_default. */
static int notify_script[16];
static unsigned notify_script_len;
static unsigned notify_script_pos;
static int notify_default;

/* Every notify attempt, whether or not it reached the phone. */
struct attempt {
    struct bt_conn *conn;
    int64_t at_ms;
    uint8_t data[16];
    uint16_t len;
    int err;
};
static struct attempt attempts[192];
static unsigned attempt_count;

static void script_notify(int err, unsigned times)
{
    while (times--) {
        REQUIRE(notify_script_len < ARRAY_SIZE(notify_script));
        notify_script[notify_script_len++] = err;
    }
}

int bt_gatt_notify(struct bt_conn *conn, const struct bt_gatt_attr *attr, const void *data, uint16_t len)
{
    ARG_UNUSED(attr);
    REQUIRE(conn != NULL && conn->refs > 0 && data != NULL && len > 0 && (size_t) len <= sizeof(attempts[0].data));
    REQUIRE(attempt_count < ARRAY_SIZE(attempts));
    int err = notify_script_pos < notify_script_len ? notify_script[notify_script_pos++] : notify_default;
    struct attempt *attempt = &attempts[attempt_count++];
    attempt->conn = conn;
    attempt->at_ms = z_stub_now_ms;
    attempt->len = len;
    attempt->err = err;
    memcpy(attempt->data, data, len);
    return err;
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
    return sim_streaming;
}

void transport_request_power_off(void) {}

int transport_off(void)
{
    return 0;
}

uint32_t mic_capture_frame(void)
{
    return sim_frame;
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
    return false;
}
bool battery_power_present(void)
{
    return false;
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
#include "../omi/src/lib/core/button.c"

static const uint8_t single_tap_bytes[8] = {SINGLE_TAP, 0, 0, 0, 0, 0, 0, 0};
static const uint8_t double_tap_no_marker[12] = {DOUBLE_TAP, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0};
/* end_checkpoint_marker(true, 33) == 0x10020, little-endian. */
static const uint8_t double_tap_marker_33[12] = {DOUBLE_TAP, 0, 0, 0, 0, 0, 0, 0, 0x20, 0x00, 0x01, 0x00};
/* end_checkpoint_marker(true, 77) == 0x1004c, little-endian. */
static const uint8_t double_tap_marker_77[12] = {DOUBLE_TAP, 0, 0, 0, 0, 0, 0, 0, 0x4c, 0x00, 0x01, 0x00};

static void reset_env(void)
{
    memset(taps, 0, sizeof(taps));
    atomic_clear(&waiting_frames);
    final_button_state[0] = 0;
    final_button_state[1] = 0;
    tap_work.scheduled = false;
    tap_work.due_ms = -1;
    z_stub_now_ms = 0;
    test_conn.refs = 0;
    other_conn.refs = 0;
    active_conn = &test_conn;
    sim_streaming = false;
    sim_frame = 0;
    notify_script_len = 0;
    notify_script_pos = 0;
    notify_default = 0;
    attempt_count = 0;
    warn_count = 0;
    last_warn[0] = '\0';
    err_count = 0;
    last_err[0] = '\0';
}

/* Advance the clock by ms, running tap_work whenever it falls due, as the system workqueue would. */
static void run_for(int64_t ms)
{
    int64_t end = z_stub_now_ms + ms;
    int64_t last_run = -1;
    unsigned same_tick_runs = 0;
    while (tap_work.scheduled && tap_work.due_ms <= end) {
        z_stub_now_ms = MAX(z_stub_now_ms, tap_work.due_ms);
        same_tick_runs = z_stub_now_ms == last_run ? same_tick_runs + 1 : 0;
        last_run = z_stub_now_ms;
        REQUIRE(same_tick_runs < 32); /* tap_work must not spin while a tap waits */
        tap_work.scheduled = false;
        service_taps(&tap_work.work);
    }
    z_stub_now_ms = end;
}

/* The n-th notification the phone received (an attempt that returned 0). */
static const struct attempt *delivered(unsigned n)
{
    for (unsigned i = 0; i < attempt_count; i++) {
        if (attempts[i].err == 0 && n-- == 0) {
            return &attempts[i];
        }
    }
    return NULL;
}

static unsigned delivered_count(void)
{
    unsigned count = 0;
    for (unsigned i = 0; i < attempt_count; i++) {
        count += attempts[i].err == 0;
    }
    return count;
}

static bool sent_bytes(const struct attempt *attempt, const uint8_t *bytes, uint16_t len)
{
    return attempt != NULL && attempt->len == len && memcmp(attempt->data, bytes, len) == 0;
}

static bool taps_idle(void)
{
    for (size_t i = 0; i < ARRAY_SIZE(taps); i++) {
        if (taps[i].phase != TAP_FREE) {
            return false;
        }
    }
    return true;
}

/* Wire format pin: an uncongested single tap is the same 8 bytes, sent once. */
static void test_single_tap_payload_unchanged(void)
{
    notify_tap();
    run_for(0);
    CHECK(attempt_count == 1);
    CHECK(sent_bytes(delivered(0), single_tap_bytes, sizeof(single_tap_bytes)));
    CHECK(attempts[0].conn == &test_conn);
    CHECK(final_button_state[0] == SINGLE_TAP); /* the GATT read still reports the last gesture */
    CHECK(test_conn.refs == 0);
    run_for(1000);
    CHECK(attempt_count == 1);
}

static void test_single_tap_retries_transient_errors(void)
{
    static const int transient[] = {-ENOMEM, -EAGAIN, -ENOBUFS, -EBUSY};
    for (size_t i = 0; i < ARRAY_SIZE(transient); i++) {
        reset_env();
        script_notify(transient[i], 1);
        notify_tap();
        CHECK(z_stub_now_ms == 0); /* the 40-ms button handler never sleeps */
        run_for(0);
        CHECK(attempt_count == 1 && attempts[0].err == transient[i]);
        CHECK(test_conn.refs == 1); /* held while the retry is pending */
        run_for(99);
        CHECK(attempt_count == 1);
        run_for(1);
        CHECK(attempt_count == 2 && attempts[1].at_ms == 100);
        CHECK(attempts[1].conn == &test_conn);
        CHECK(sent_bytes(delivered(0), single_tap_bytes, sizeof(single_tap_bytes)));
        CHECK(test_conn.refs == 0);
        run_for(1000);
        CHECK(attempt_count == 2);
    }
}

static void test_single_tap_retries_stop_at_limit(void)
{
    script_notify(-ENOMEM, 8);
    notify_tap();
    run_for(1000);
    CHECK(attempt_count == 4); /* the first attempt and three retries */
    for (unsigned i = 0; i < 4; i++) {
        CHECK(attempts[i].at_ms == (int64_t) (100 * i));
        CHECK(attempts[i].conn == &test_conn);
        CHECK(sent_bytes(&attempts[i], single_tap_bytes, sizeof(single_tap_bytes)));
    }
    CHECK(delivered_count() == 0);
    CHECK(test_conn.refs == 0);
    CHECK(taps_idle());
    char dropped[64];
    snprintf(dropped, sizeof(dropped), "Single tap notify attempt 4 failed: %d", -ENOMEM);
    CHECK(warn_count == 4 && strcmp(last_warn, dropped) == 0);
    run_for(5000);
    CHECK(attempt_count == 4);
}

static void test_single_tap_stops_when_link_drops(void)
{
    /* A non-retryable error ends the tap at once. */
    script_notify(-ENOTCONN, 1);
    notify_tap();
    run_for(1000);
    CHECK(attempt_count == 1);
    CHECK(test_conn.refs == 0);
    CHECK(taps_idle());
    CHECK(warn_count == 1);

    /* The phone reconnects while a retry is pending. The retry stays on the original
     * connection, which reports the drop, so the tap ends there. */
    reset_env();
    script_notify(-ENOMEM, 1);
    script_notify(-ENOTCONN, 1);
    notify_tap();
    run_for(0);
    active_conn = &other_conn;
    run_for(1000);
    CHECK(attempt_count == 2);
    CHECK(attempts[1].conn == &test_conn);
    CHECK(test_conn.refs == 0 && other_conn.refs == 0);
    CHECK(taps_idle());
}

static void test_single_tap_retry_keeps_its_payload(void)
{
    script_notify(-ENOMEM, 1);
    notify_tap();
    run_for(40);
    notify_press();
    run_for(20);
    notify_unpress();
    CHECK(final_button_state[0] == BUTTON_RELEASE);
    run_for(100);
    const struct attempt *tap = NULL;
    for (unsigned i = 0; i < attempt_count; i++) {
        if (attempts[i].err == 0 && attempts[i].data[0] == SINGLE_TAP) {
            tap = &attempts[i];
        }
    }
    CHECK(tap != NULL && tap->at_ms == 100);
    CHECK(sent_bytes(tap, single_tap_bytes, sizeof(single_tap_bytes)));
    CHECK(test_conn.refs == 0);
}

/* A double tap recognized behind a single tap that is still retrying keeps its capture frame. Here the
 * single is submitted before that frame goes out, so the double keeps both its place and its marker. */
static void test_double_behind_single_keeps_marker(void)
{
    sim_streaming = true;
    sim_frame = 9;
    script_notify(-ENOMEM, 2); /* the single tap's attempts at 640 and 740 */
    run_for(640);
    notify_tap();
    run_for(120);
    CHECK(attempt_count == 2);
    notify_double_tap(); /* 760 ms */
    CHECK(atomic_get(&waiting_frames) == 1);
    run_for(80);
    CHECK(delivered_count() == 1 && delivered(0)->at_ms == 840);
    CHECK(sent_bytes(delivered(0), single_tap_bytes, sizeof(single_tap_bytes)));
    run_for(200);
    CHECK(attempt_count == 3);                   /* the double still waits for its frame */
    button_audio_frame(&test_conn, 9, true, 77); /* 1040 ms */
    CHECK(delivered_count() == 2 && delivered(1)->at_ms == 1040);
    CHECK(sent_bytes(delivered(1), double_tap_marker_77, sizeof(double_tap_marker_77)));
    CHECK(atomic_get(&waiting_frames) == 0);
    run_for(1000);
    CHECK(attempt_count == 4);
    CHECK(test_conn.refs == 0);
    CHECK(taps_idle());
}

/* The other order: the double's frame goes out while the single is still retrying. The double
 * gives up its marker and is submitted right after the single. */
static void test_double_behind_single_falls_back(void)
{
    sim_streaming = true;
    sim_frame = 9;
    script_notify(-ENOMEM, 3); /* the single tap's attempts at 640, 740 and 840 */
    run_for(640);
    notify_tap();
    run_for(120);
    notify_double_tap(); /* 760 ms */
    run_for(40);
    button_audio_frame(&test_conn, 9, true, 77); /* 800 ms: the single is still unsent */
    CHECK(attempt_count == 2);
    CHECK(atomic_get(&waiting_frames) == 0);
    run_for(139);
    CHECK(attempt_count == 3 && delivered_count() == 0);
    run_for(1);
    CHECK(delivered_count() == 2);
    CHECK(sent_bytes(delivered(0), single_tap_bytes, sizeof(single_tap_bytes)));
    CHECK(sent_bytes(delivered(1), double_tap_no_marker, sizeof(double_tap_no_marker)));
    CHECK(delivered(0)->at_ms == 940 && delivered(1)->at_ms == 940);
    CHECK(test_conn.refs == 0);
    CHECK(taps_idle());
}

/* A double whose frame is withheld must not hold later single taps until its 2 s deadline. A single
 * comes at least 680 ms after a double, so it releases the double, which goes first with marker 0. */
static void test_single_releases_waiting_double(void)
{
    sim_streaming = true;
    sim_frame = 7;
    run_for(120);
    notify_double_tap(); /* 120 ms: waits for frame 7, which the sender withholds */
    CHECK(atomic_get(&waiting_frames) == 1);
    run_for(760);
    CHECK(attempt_count == 0);
    notify_tap(); /* 880 ms */
    CHECK(atomic_get(&waiting_frames) == 0);
    run_for(0);
    CHECK(delivered_count() == 2);
    CHECK(sent_bytes(delivered(0), double_tap_no_marker, sizeof(double_tap_no_marker)));
    CHECK(sent_bytes(delivered(1), single_tap_bytes, sizeof(single_tap_bytes)));
    CHECK(delivered(0)->at_ms == 880 && delivered(1)->at_ms == 880);
    CHECK(warn_count == 1 && strcmp(last_warn, "Double tap capture released for a single tap") == 0);
    run_for(800);
    notify_tap(); /* 1680 ms */
    run_for(0);
    CHECK(delivered_count() == 3 && delivered(2)->at_ms == 1680);
    CHECK(sent_bytes(delivered(2), single_tap_bytes, sizeof(single_tap_bytes)));
    run_for(320);
    button_audio_frame(&test_conn, 7, true, 33); /* the withheld frame finally goes out */
    run_for(1000);
    CHECK(attempt_count == 3);
    CHECK(warn_count == 1);
    CHECK(test_conn.refs == 0);
    CHECK(taps_idle());
}

/* Behind another double, a double keeps its own capture frame and deadline. Once the newer double
 * queues, the older one waits at most 600 ms from recognition: its frame is already later than that,
 * so it goes at once with marker 0, and the newer one keeps its own 2 s deadline. */
static void test_doubles_keep_their_own_capture_deadlines(void)
{
    sim_streaming = true;
    sim_frame = 7;
    notify_double_tap(); /* 0 ms, frame 7; the sender has stalled */
    run_for(1000);
    CHECK(attempt_count == 0);
    sim_frame = 8;
    notify_double_tap(); /* 1000 ms, frame 8: frame 7 is already 1000 ms late */
    CHECK(atomic_get(&waiting_frames) == 1);
    run_for(0);
    CHECK(attempt_count == 1 && attempts[0].at_ms == 1000);
    CHECK(warn_count == 1 && strcmp(last_warn, "Double tap capture released for a newer double tap") == 0);
    run_for(1999);
    CHECK(attempt_count == 1);
    run_for(1);
    CHECK(attempt_count == 2 && attempts[1].at_ms == 3000);
    CHECK(sent_bytes(delivered(0), double_tap_no_marker, sizeof(double_tap_no_marker)));
    CHECK(sent_bytes(delivered(1), double_tap_no_marker, sizeof(double_tap_no_marker)));
    CHECK(warn_count == 2 && strcmp(last_warn, "Double tap capture deadline expired") == 0);
    CHECK(atomic_get(&waiting_frames) == 0);
    CHECK(test_conn.refs == 0);
    CHECK(taps_idle());
}

/* kodjima33's mixed sequence from the button FSM at 40 ms samples: doubles at 120 and 1120 ms with
 * both frames withheld, then a single at 1880 ms. The app ignores a double tap while a mute toggle is
 * still in progress, so the two doubles must not go out together: the older goes when the newer
 * queues, the newer when the single does. The late frames send nothing more. */
static void test_two_doubles_and_single_stay_apart(void)
{
    sim_streaming = true;
    sim_frame = 7;
    run_for(120);
    notify_double_tap(); /* 120 ms, frame 7, withheld */
    run_for(1000);
    CHECK(attempt_count == 0);
    sim_frame = 8;
    notify_double_tap(); /* 1120 ms, frame 8, withheld */
    run_for(0);
    CHECK(delivered_count() == 1 && delivered(0)->at_ms == 1120);
    CHECK(sent_bytes(delivered(0), double_tap_no_marker, sizeof(double_tap_no_marker)));
    CHECK(atomic_get(&waiting_frames) == 1);
    run_for(760);
    CHECK(attempt_count == 1);
    notify_tap(); /* 1880 ms */
    run_for(0);
    CHECK(delivered_count() == 3);
    CHECK(sent_bytes(delivered(1), double_tap_no_marker, sizeof(double_tap_no_marker)));
    CHECK(sent_bytes(delivered(2), single_tap_bytes, sizeof(single_tap_bytes)));
    CHECK(delivered(1)->at_ms == 1880 && delivered(2)->at_ms == 1880);
    button_audio_frame(&test_conn, 7, true, 33); /* the withheld frames finally go out */
    button_audio_frame(&test_conn, 8, true, 34);
    run_for(3000);
    CHECK(attempt_count == 3);
    CHECK(atomic_get(&waiting_frames) == 0);
    CHECK(test_conn.refs == 0);
    CHECK(taps_idle());
}

/* Slots are reused first-free, so a newer tap can sit at a lower index than an older one.
 * Submission must follow arrival, not slot index. */
static void test_order_follows_arrival_not_slot_index(void)
{
    sim_streaming = true;
    sim_frame = 7;
    script_notify(-ENOMEM, 2); /* the first single tap's attempts at 0 and 100 */
    script_notify(0, 1);       /* ... submitted at 200 */
    script_notify(-ENOMEM, 1); /* the double tap's first attempt */
    notify_tap();              /* slot 0 */
    run_for(120);
    notify_double_tap(); /* 120 ms: slot 1, behind the single, waiting for frame 7 */
    CHECK(atomic_get(&waiting_frames) == 1);
    run_for(80);
    CHECK(delivered_count() == 1 && delivered(0)->at_ms == 200);
    CHECK(taps[0].phase == TAP_FREE && taps[1].phase == TAP_WAIT_FRAME);
    run_for(680);
    notify_tap(); /* 880 ms: takes free slot 0, below the older double, and releases it */
    CHECK(taps[0].phase == TAP_READY && taps[0].frame == 0);
    CHECK(taps[1].phase == TAP_READY && taps[1].frame == 7);
    run_for(99);
    CHECK(attempt_count == 4 && delivered_count() == 1); /* the double failed at 880; the newer single waits */
    run_for(1);
    CHECK(delivered_count() == 3);
    CHECK(sent_bytes(delivered(1), double_tap_no_marker, sizeof(double_tap_no_marker)));
    CHECK(sent_bytes(delivered(2), single_tap_bytes, sizeof(single_tap_bytes)));
    CHECK(delivered(1)->at_ms == 980 && delivered(2)->at_ms == 980);
    CHECK(test_conn.refs == 0);
    CHECK(taps_idle());
}

/* kodjima33's stress test: n double taps at the 160 ms minimum spacing while audio streams, no frame
 * ever sent and every notify failing, then time to drain. Only the first tap in line is retried, so
 * the queue drains one tap per 300 ms. */
static void saturate(int n)
{
    sim_streaming = true;
    sim_frame = 7;
    notify_default = -ENOMEM;
    for (int i = 0; i < n; i++) {
        notify_double_tap();
        REQUIRE(test_conn.refs <= 16); /* at most one reference per slot */
        run_for(160);
    }
    run_for(10000);
}

/* Each newer double bounds the older one's frame wait, so 24 taps fit in the sixteen slots. At 40,
 * six find every slot taken. */
static void test_queue_saturation_and_recovery(void)
{
    saturate(24);
    CHECK(err_count == 0);
    CHECK(attempt_count == 96); /* 24 taps, four attempts each */
    CHECK(test_conn.refs == 0);

    reset_env();
    saturate(40);
    CHECK(err_count == 6 && strcmp(last_err, "Double tap queue full") == 0);
    CHECK(attempt_count == 136); /* 34 queued taps, four attempts each */
    CHECK(delivered_count() == 0);
    CHECK(test_conn.refs == 0); /* refused taps release their reference at once, queued ones when dropped */
    CHECK(taps_idle());
    CHECK(atomic_get(&waiting_frames) == 0);

    /* Once drained, the queue takes a fresh tap. */
    notify_default = 0;
    notify_tap();
    run_for(0);
    CHECK(attempt_count == 137);
    CHECK(sent_bytes(delivered(0), single_tap_bytes, sizeof(single_tap_bytes)));
    CHECK(test_conn.refs == 0);
    CHECK(taps_idle());
}

/* Wire format pin: both double-tap shapes are unchanged when nothing is queued ahead. */
static void test_double_tap_payloads_unchanged(void)
{
    notify_double_tap();
    run_for(0);
    CHECK(sent_bytes(delivered(0), double_tap_no_marker, sizeof(double_tap_no_marker)));
    CHECK(test_conn.refs == 0);

    reset_env();
    sim_streaming = true;
    sim_frame = 7;
    notify_double_tap();
    CHECK(atomic_get(&waiting_frames) == 1);
    CHECK(final_button_state[0] == DOUBLE_TAP);
    run_for(40);
    CHECK(attempt_count == 0);
    button_audio_frame(&test_conn, 7, true, 33);
    CHECK(attempt_count == 1);
    CHECK(sent_bytes(delivered(0), double_tap_marker_33, sizeof(double_tap_marker_33)));
    CHECK(atomic_get(&waiting_frames) == 0);
    run_for(1000);
    CHECK(attempt_count == 1);
    CHECK(test_conn.refs == 0);
}

static const struct {
    const char *name;
    void (*run)(void);
} cases[] = {
    {"single tap payload unchanged", test_single_tap_payload_unchanged},
    {"single tap retries ENOMEM/EAGAIN/ENOBUFS/EBUSY", test_single_tap_retries_transient_errors},
    {"single tap retries stop at the limit", test_single_tap_retries_stop_at_limit},
    {"single tap stops when the link drops", test_single_tap_stops_when_link_drops},
    {"single tap retry keeps its own payload", test_single_tap_retry_keeps_its_payload},
    {"double tap behind a single keeps its marker", test_double_behind_single_keeps_marker},
    {"double tap behind a single falls back to marker 0", test_double_behind_single_falls_back},
    {"single tap releases a waiting double tap", test_single_releases_waiting_double},
    {"double taps keep their own capture deadlines", test_doubles_keep_their_own_capture_deadlines},
    {"two doubles and a single stay apart", test_two_doubles_and_single_stay_apart},
    {"order follows arrival, not slot index", test_order_follows_arrival_not_slot_index},
    {"queue saturation and recovery", test_queue_saturation_and_recovery},
    {"double tap payloads unchanged", test_double_tap_payloads_unchanged},
};

int main(void)
{
    unsigned failed = 0;
    for (size_t i = 0; i < ARRAY_SIZE(cases); i++) {
        reset_env();
        case_failure[0] = '\0';
        cases[i].run();
        if (case_failure[0]) {
            failed++;
            printf("FAIL %s\n     %s\n", cases[i].name, case_failure);
        } else {
            printf("PASS %s\n", cases[i].name);
        }
    }
    if (failed) {
        printf("button.c tap retry: %u of %zu cases failed\n", failed, ARRAY_SIZE(cases));
        return 1;
    }
    printf("button.c tap retry: %zu of %zu cases passed\n", ARRAY_SIZE(cases), ARRAY_SIZE(cases));
    return 0;
}
