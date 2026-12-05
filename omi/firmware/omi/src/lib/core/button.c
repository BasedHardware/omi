#include "button.h"

#include <zephyr/bluetooth/bluetooth.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/l2cap.h>
#include <zephyr/bluetooth/services/bas.h>
#include <zephyr/bluetooth/uuid.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/input/input.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/pm/device_runtime.h>
#include <zephyr/sys/byteorder.h>
#include <zephyr/sys/poweroff.h>

#include "end_checkpoint.h"
#include "haptic.h"
#include "imu.h"
#include "led.h"
#include "mic.h"
#include "speaker.h"
#include "tap_sequence.h"
#include "transport.h"
#include "wdog_facade.h"
#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE
#include "sd_card.h"
#endif

LOG_MODULE_REGISTER(button, CONFIG_LOG_DEFAULT_LEVEL);

extern bool is_off;

static void button_ccc_config_changed_handler(const struct bt_gatt_attr *attr, uint16_t value);
static ssize_t button_data_read_characteristic(struct bt_conn *conn,
                                               const struct bt_gatt_attr *attr,
                                               void *buf,
                                               uint16_t len,
                                               uint16_t offset);

static struct bt_uuid_128 button_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x23BA7924, 0x0000, 0x1000, 0x7450, 0x346EAC492E92));
static struct bt_uuid_128 button_characteristic_data_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x23BA7925, 0x0000, 0x1000, 0x7450, 0x346EAC492E92));
static struct bt_uuid_128 button_characteristic_taps_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0x23BA7926, 0x0000, 0x1000, 0x7450, 0x346EAC492E92));

static struct bt_gatt_attr button_service_attr[] = {
    BT_GATT_PRIMARY_SERVICE(&button_uuid),
    BT_GATT_CHARACTERISTIC(&button_characteristic_data_uuid.uuid,
                           BT_GATT_CHRC_READ | BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_READ,
                           button_data_read_characteristic,
                           NULL,
                           NULL),
    BT_GATT_CCC(button_ccc_config_changed_handler, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),
    BT_GATT_CHARACTERISTIC(&button_characteristic_taps_uuid.uuid,
                           BT_GATT_CHRC_NOTIFY,
                           BT_GATT_PERM_NONE,
                           NULL,
                           NULL,
                           NULL),
    BT_GATT_CCC(button_ccc_config_changed_handler, BT_GATT_PERM_READ | BT_GATT_PERM_WRITE),
};

static struct bt_gatt_service button_service = BT_GATT_SERVICE(button_service_attr);

static void button_ccc_config_changed_handler(const struct bt_gatt_attr *attr, uint16_t value)
{
    if (value == BT_GATT_CCC_NOTIFY) {
        LOG_INF("Client subscribed for notifications");
    } else if (value == 0) {
        LOG_INF("Client unsubscribed from notifications");
    } else {
        LOG_ERR("Invalid CCC value: %u", value);
    }
}
static const struct device *const buttons = DEVICE_DT_GET(DT_ALIAS(buttons));
static const struct gpio_dt_spec usr_btn = GPIO_DT_SPEC_GET_OR(DT_NODELABEL(usr_btn), gpios, {0});

static bool was_pressed = false;

// Using GPIO callback due to the lower priority of the input subsystem vs. storage.c's thread that prevents the
// callback from working properly.
#define BUTTON_CHECK_INTERVAL 40 // 0.04 seconds, 25 Hz

void check_button_level(struct k_work *work_item);

K_WORK_DELAYABLE_DEFINE(button_work, check_button_level);

#define DEFAULT_STATE 0
#define SINGLE_TAP 1
#define DOUBLE_TAP 2
#define LONG_TAP 3
#define BUTTON_PRESS 4
#define BUTTON_RELEASE 5

// 4 is button down, 5 is button up
static FSM_STATE_T current_button_state = IDLE;

static int final_button_state[2] = {0, 0};

static inline void notify_press()
{
    final_button_state[0] = BUTTON_PRESS;
    LOG_INF("Button pressed");
    struct bt_conn *conn = get_current_connection();
    if (conn != NULL) {
        bt_gatt_notify(conn, &button_service.attrs[1], &final_button_state, sizeof(final_button_state));
    }
}

static inline void notify_unpress()
{
    final_button_state[0] = BUTTON_RELEASE;
    LOG_INF("Button released");
    struct bt_conn *conn = get_current_connection();
    if (conn != NULL) {
        bt_gatt_notify(conn, &button_service.attrs[1], &final_button_state, sizeof(final_button_state));
    }
}

static inline void notify_tap()
{
    final_button_state[0] = SINGLE_TAP;
    LOG_INF("Button single tap");
    struct bt_conn *conn = get_current_connection();
    if (conn != NULL) {
        bt_gatt_notify(conn, &button_service.attrs[1], &final_button_state, sizeof(final_button_state));
    }
}

/* A double tap takes at least four 40-ms button samples. Sixteen slots
 * cover the 2 s capture deadline and the three 100-ms retries even when
 * the sender stalls. Each slot holds its original connection until done. */
enum tap_phase { TAP_FREE, TAP_WAIT_FRAME, TAP_READY, TAP_SENDING };
struct pending_tap {
    struct bt_conn *conn;
    uint32_t frame;
    uint32_t marker;
    int64_t due;
    enum tap_phase phase;
    unsigned retries;
};
static struct pending_tap taps[16];
static struct k_spinlock tap_lock;
static atomic_t waiting_frames;
static void service_taps(struct k_work *work);
static K_WORK_DELAYABLE_DEFINE(tap_work, service_taps);

static bool notify_can_retry(int error)
{
    return error == -ENOMEM || error == -EAGAIN || error == -ENOBUFS || error == -EBUSY;
}

static void send_tap(struct pending_tap *tap, bool ordered)
{
    uint8_t payload[12] = {DOUBLE_TAP};
    sys_put_le32(tap->marker, payload + 8);
    int err = bt_gatt_notify(tap->conn, &button_service.attrs[1], payload, sizeof(payload));
    if (ordered && tap->marker) {
        /* Try the same short retries as audio while the pusher still owns the order. */
        for (int attempt = 0; attempt < 2 && notify_can_retry(err); attempt++) {
            k_sleep(K_MSEC(1));
            err = bt_gatt_notify(tap->conn, &button_service.attrs[1], payload, sizeof(payload));
        }
    }
    if (err) {
        LOG_WRN("Double tap notify attempt %u failed: %d", 1 + tap->retries, err);
    }
    struct bt_conn *release = NULL;
    k_spinlock_key_t key = k_spin_lock(&tap_lock);
    if (notify_can_retry(err) && tap->retries < 3) {
        /* A deferred notification can no longer prove ordering against the audio bearer. */
        tap->marker = 0;
        tap->retries++;
        tap->due = k_uptime_get() + 100;
        tap->phase = TAP_READY;
    } else {
        release = tap->conn;
        tap->phase = TAP_FREE;
    }
    k_spin_unlock(&tap_lock, key);
    if (release) {
        bt_conn_unref(release);
    } else {
        k_work_reschedule(&tap_work, K_NO_WAIT);
    }
}

static void service_taps(struct k_work *work)
{
    int64_t next = INT64_MAX;
    for (size_t i = 0; i < ARRAY_SIZE(taps); i++) {
        struct pending_tap *tap = &taps[i];
        bool send = false, expired = false;
        k_spinlock_key_t key = k_spin_lock(&tap_lock);
        if (tap->phase == TAP_READY || tap->phase == TAP_WAIT_FRAME) {
            if (tap->due <= k_uptime_get()) {
                expired = tap->phase == TAP_WAIT_FRAME;
                if (expired) {
                    atomic_dec(&waiting_frames);
                }
                tap->phase = TAP_SENDING;
                send = true;
            } else {
                next = MIN(next, tap->due);
            }
        }
        k_spin_unlock(&tap_lock, key);
        if (expired) {
            LOG_WRN("Double tap capture deadline expired");
        }
        if (send) {
            send_tap(tap, false);
        }
    }
    if (next != INT64_MAX) {
        k_work_schedule(&tap_work, K_MSEC(CLAMP(next - k_uptime_get(), 0, 25)));
    }
}

/* Sender owns packet_next_index. Resolve immediately after the matching
 * frame and before dequeuing subsequent audio on the same ATT bearer. */
void button_audio_frame(struct bt_conn *conn, uint32_t frame, bool sent, uint16_t next_packet)
{
    if (!atomic_get(&waiting_frames)) {
        return;
    }
    for (size_t i = 0; i < ARRAY_SIZE(taps); i++) {
        struct pending_tap *tap = &taps[i];
        k_spinlock_key_t key = k_spin_lock(&tap_lock);
        bool reached = tap->phase == TAP_WAIT_FRAME && (int32_t) (frame - tap->frame) >= 0;
        if (reached) {
            atomic_dec(&waiting_frames);
            tap->marker = end_checkpoint_marker(sent && tap->conn == conn && tap->frame == frame, next_packet);
            tap->phase = TAP_SENDING;
        }
        k_spin_unlock(&tap_lock, key);
        if (reached) {
            send_tap(tap, true);
        }
    }
}

static void notify_double_tap(void)
{
    final_button_state[0] = DOUBLE_TAP;
    struct bt_conn *conn = get_current_connection_ref();
    if (!conn) {
        return;
    }
    bool streaming = transport_audio_streaming(conn);
    k_spinlock_key_t key = k_spin_lock(&tap_lock);
    uint32_t frame = streaming ? mic_capture_frame() : 0;
    for (size_t i = 0; i < ARRAY_SIZE(taps); i++) {
        if (taps[i].phase == TAP_FREE) {
            if (frame) {
                atomic_inc(&waiting_frames);
            }
            taps[i] = (struct pending_tap){
                .conn = conn,
                .frame = frame,
                .due = k_uptime_get() + (frame ? 2000 : 0),
                .phase = frame ? TAP_WAIT_FRAME : TAP_READY,
            };
            k_spin_unlock(&tap_lock, key);
            k_work_reschedule(&tap_work, K_NO_WAIT);
            return;
        }
    }
    k_spin_unlock(&tap_lock, key);
    LOG_ERR("Double tap queue full");
    bt_conn_unref(conn);
}

static inline void notify_tap_sequence(enum tap_sequence_event event, uint8_t count)
{
    uint8_t payload[2] = {event, count};
    LOG_INF("Button tap sequence event %d count %d", event, count);
    struct bt_conn *conn = get_current_connection();
    if (conn != NULL) {
        bt_gatt_notify(conn, &button_service.attrs[4], payload, sizeof(payload));
    }
}

static inline void notify_long_tap()
{
    final_button_state[0] = LONG_TAP; // button press
    LOG_INF("Button long tap");
    struct bt_conn *conn = get_current_connection();
    if (conn != NULL) {
        bt_gatt_notify(conn, &button_service.attrs[1], &final_button_state, sizeof(final_button_state));
    }
}

#define BUTTON_PRESSED 1
#define BUTTON_RELEASED 0

#define TAP_THRESHOLD 300     // 300 ms for single tap
#define DOUBLE_TAP_WINDOW 600 // 600 ms maximum for double-tap
#define LONG_PRESS_TIME 3000  // 3000 ms for long press (power off)
#define POWEROFF_RELEASE_WAIT_MS 60000
#define POWEROFF_RELEASE_POLL_MS 50

typedef enum {
    BUTTON_EVENT_NONE,
    BUTTON_EVENT_SINGLE_TAP,
    BUTTON_EVENT_DOUBLE_TAP,
    BUTTON_EVENT_LONG_PRESS,
    BUTTON_EVENT_RELEASE
} ButtonEvent;

static uint32_t current_time = 0;
static uint32_t btn_press_start_time;
static uint32_t btn_release_time;
static uint32_t btn_last_tap_time;
static bool btn_is_pressed;

static u_int8_t btn_last_event = BUTTON_EVENT_NONE;

static struct tap_sequence tap_seq;

void check_button_level(struct k_work *work_item)
{
    current_time = current_time + 1;

    u_int8_t btn_state = was_pressed ? BUTTON_PRESSED : BUTTON_RELEASED;

    uint8_t tap_count = 0;
    enum tap_sequence_event tap_event = tap_sequence_update(&tap_seq, was_pressed, k_uptime_get_32(), &tap_count);
    if (tap_event != TAP_SEQUENCE_NONE) {
        notify_tap_sequence(tap_event, tap_count);
    }

    ButtonEvent event = BUTTON_EVENT_NONE;

    // Debouncing pressed state
    if (btn_state == BUTTON_PRESSED && !btn_is_pressed) {
        btn_is_pressed = true;
        btn_press_start_time = current_time;
    } else if (btn_state == BUTTON_RELEASED && btn_is_pressed) {
        btn_is_pressed = false;
        btn_release_time = current_time;

        // Check for double tap
        uint32_t press_duration = (btn_release_time - btn_press_start_time) * BUTTON_CHECK_INTERVAL;
        if (press_duration < TAP_THRESHOLD) {
            if (btn_last_tap_time > 0 &&
                (current_time - btn_last_tap_time) * BUTTON_CHECK_INTERVAL < DOUBLE_TAP_WINDOW) {
                notify_double_tap();
                event = BUTTON_EVENT_DOUBLE_TAP;
                btn_last_tap_time = 0; // Reset double-tap / single-tap detection
            } else {
                btn_last_tap_time = current_time;
            }
        }
    }

    // Check for single tap
    if (btn_state == BUTTON_RELEASED && !btn_is_pressed) {
        uint32_t press_duration = (btn_release_time - btn_press_start_time) * BUTTON_CHECK_INTERVAL;
        if (press_duration < TAP_THRESHOLD && btn_last_tap_time > 0 &&
            (current_time - btn_press_start_time) * BUTTON_CHECK_INTERVAL > TAP_THRESHOLD) {
            event = BUTTON_EVENT_SINGLE_TAP;
            btn_last_tap_time = 0;
        } else if ((current_time - btn_press_start_time) * BUTTON_CHECK_INTERVAL > TAP_THRESHOLD) {
            event = BUTTON_EVENT_RELEASE;
        }
    }

    // Check for long press
    if (btn_is_pressed && (current_time - btn_press_start_time) * BUTTON_CHECK_INTERVAL >= LONG_PRESS_TIME) {
        event = BUTTON_EVENT_LONG_PRESS;
    }

    // Single tap
    if (event == BUTTON_EVENT_SINGLE_TAP) {
        LOG_INF("single tap detected\n");
        btn_last_event = event;

        notify_tap();
    }

    // Double tap
    if (event == BUTTON_EVENT_DOUBLE_TAP) {
        LOG_INF("double tap detected\n");
        btn_last_event = event;
        /* Notify only (3.0.21 behaviour). 3.0.23's offline local mute toggle
         * ignored the app's configured action and had no feedback (3.0.24). */
    }

    // Long press, one time event
    if (event == BUTTON_EVENT_LONG_PRESS && btn_last_event != BUTTON_EVENT_LONG_PRESS) {
        LOG_INF("long press detected\n");
        btn_last_event = event;
        turnoff_all();
    }

    // Releases, one time event
    if (event == BUTTON_EVENT_RELEASE && btn_last_event != BUTTON_EVENT_RELEASE) {
        LOG_PRINTK("release detected\n");
        btn_last_event = event;
        notify_unpress();

        // Reset
        current_time = 0;
        btn_press_start_time = 0;
        btn_release_time = 0;
        btn_last_tap_time = 0;
    }
    if (event == BUTTON_EVENT_RELEASE) {
        current_button_state = GRACE;
    }

    k_work_reschedule(&button_work, K_MSEC(BUTTON_CHECK_INTERVAL));
}

static ssize_t button_data_read_characteristic(struct bt_conn *conn,
                                               const struct bt_gatt_attr *attr,
                                               void *buf,
                                               uint16_t len,
                                               uint16_t offset)
{
    LOG_INF("button_data_read_characteristic");
    LOG_PRINTK("was_pressed: %d\n", final_button_state[0]);
    return bt_gatt_attr_read(conn, attr, buf, len, offset, &final_button_state, sizeof(final_button_state));
}

static struct gpio_callback button_cb_data;

static void button_gpio_callback(const struct device *dev, struct gpio_callback *cb, uint32_t pins)
{
    was_pressed = (gpio_pin_get_dt(&usr_btn) == 1);
    LOG_INF("Button %s (GPIO callback)", was_pressed ? "pressed" : "released");
}

int button_regist_callback()
{
    int ret;

    // Configure GPIO as input with pull-up
    ret = gpio_pin_configure_dt(&usr_btn, GPIO_INPUT);
    if (ret < 0) {
        LOG_ERR("Failed to configure button GPIO (%d)", ret);
        return ret;
    }

    // Setup interrupt on both edges
    ret = gpio_pin_interrupt_configure_dt(&usr_btn, GPIO_INT_EDGE_BOTH);
    if (ret < 0) {
        LOG_ERR("Failed to configure button interrupt (%d)", ret);
        return ret;
    }

    // Register callback
    gpio_init_callback(&button_cb_data, button_gpio_callback, BIT(usr_btn.pin));
    gpio_add_callback(usr_btn.port, &button_cb_data);

    LOG_INF("Button initialized with GPIO interrupt");

    return 0;
}

int button_init()
{
    int ret;

    // Initialize the buttons device from evt
    if (!device_is_ready(buttons)) {
        LOG_ERR("Buttons device not ready");
        return -ENODEV;
    }

    // Enable runtime power management for the buttons device
    ret = pm_device_runtime_get(buttons);
    if (ret < 0) {
        LOG_ERR("Failed to enable buttons device (%d)", ret);
        return ret;
    }

    // Regist callback
    ret = button_regist_callback();
    if (ret < 0) {
        LOG_ERR("Failed to register buttons callback (%d)", ret);
        return ret;
    }

    return 0;
}

void activate_button_work()
{
    k_work_schedule(&button_work, K_MSEC(BUTTON_CHECK_INTERVAL));
}

void register_button_service()
{
    bt_gatt_service_register(&button_service);
}

FSM_STATE_T get_current_button_state()
{
    return current_button_state;
}

void turnoff_all()
{
    int rc;

    // Immediate feedback: LED off and haptic
    led_off();
    // Set is_off immediately so set_led_state() keeps LEDs off
    is_off = true;

#ifdef CONFIG_OMI_ENABLE_HAPTIC
    play_haptic_milli(100);
    k_msleep(300);
    haptic_off();
#endif

    // Delays for stability
    k_msleep(1000);

    // Always turn off microphone
    mic_off();

    // // Enter the low power mode
    transport_off();
    k_msleep(300);

    // Turn off speaker if enabled
#ifdef CONFIG_OMI_ENABLE_SPEAKER
    speaker_off();
    k_msleep(100);
#endif

    // Turn off accelerometer if enabled
#ifdef CONFIG_OMI_ENABLE_ACCELEROMETER
    accel_off();
    k_msleep(100);
#endif

    /* Close the mount gate first: a failing card is off between backoff
     * retries, so is_sd_on() alone would let a retry power it back on. */
    sd_begin_shutdown();
    if (is_sd_on()) {
        app_sd_off();
    }
    k_msleep(300);

    // Put the buttons device to sleep if button is enabled
#ifdef CONFIG_OMI_ENABLE_BUTTON
    pm_device_runtime_put(buttons);
    k_msleep(100);
#endif

    // Disable USB if enabled
#ifdef CONFIG_OMI_ENABLE_USB
    NRF_USBD->INTENCLR = 0xFFFFFFFF;
#endif

    // Log system power off
    LOG_INF("System powering off");

    // Configure usr_btn as input with interrupt to allow wake-up
    rc = gpio_pin_configure_dt(&usr_btn, GPIO_INPUT);
    if (rc < 0) {
        LOG_ERR("Could not configure usr_btn GPIO (%d)", rc);
        return;
    }

    /* Wait for release before arming the level wake. Armed while the button is
     * still held, System OFF wakes at once, and that wake begins with a held
     * button (committee item 5). A stuck button gives up after a bounded wait
     * and then wakes on release instead, so a jammed button can never start a
     * boot with the button held (on a charger that would be the manual SAFE
     * gesture). */
    for (int waited = 0; gpio_pin_get_dt(&usr_btn) > 0 && waited < POWEROFF_RELEASE_WAIT_MS;
         waited += POWEROFF_RELEASE_POLL_MS) {
        watchdog_feed();
        k_msleep(POWEROFF_RELEASE_POLL_MS);
    }

    rc = watchdog_deinit();
    if (rc < 0) {
        LOG_WRN("Watchdog cannot stop (%d); proceeding to System OFF", rc);
    }

    /* Persist an IMU timestamp base so we can estimate time across system_off. */
    lsm6dsl_time_prepare_for_system_off();
    k_msleep(1000);

    /* Arm the wake as the very last step. A level interrupt keeps firing while
     * its level holds; armed before the sleep above (3.0.23), a press in that
     * window re-ran the runtime callback continuously, starving this thread so
     * System OFF never came and the unstoppable watchdog reset the pendant.
     * The runtime callback is removed, then the level is sampled and the wake
     * armed with interrupts masked; sys_poweroff() keeps them masked. */
    bool still_held = gpio_pin_get_dt(&usr_btn) > 0;
    if (still_held) {
        LOG_WRN("usr_btn still held at power-off: waking on release instead");
    }
    LOG_INF("Entering system off; press usr_btn to restart");
    (void) gpio_remove_callback(usr_btn.port, &button_cb_data);
    unsigned int key = irq_lock();
    still_held = gpio_pin_get_dt(&usr_btn) > 0;
    rc = gpio_pin_interrupt_configure_dt(&usr_btn, still_held ? GPIO_INT_LEVEL_HIGH : GPIO_INT_LEVEL_LOW);
    if (rc < 0) {
        irq_unlock(key);
        LOG_ERR("Could not configure usr_btn GPIO interrupt (%d)", rc);
        return;
    }

    // Power off the system using sys_poweroff
    sys_poweroff();
}

void force_button_state(FSM_STATE_T state)
{
    current_button_state = state;
}
