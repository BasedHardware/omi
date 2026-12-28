#include "lib/core/haptic.h"

#include <string.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/uuid.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>

LOG_MODULE_REGISTER(haptic, CONFIG_LOG_DEFAULT_LEVEL);

#define MAX_HAPTIC_DURATION 5000

static const struct gpio_dt_spec haptic_pin = GPIO_DT_SPEC_GET_OR(DT_NODELABEL(motor_pin), gpios, {0});

// P0.25 is a local nRF GPIO. Serialize BLE, shutdown, work and timer IRQ pin changes.
static struct k_spinlock haptic_lock;
static bool enabled;
static int64_t started_at;
static int64_t off_at;
static int64_t cutoff_at;
static struct k_work_delayable haptic_off_work;

static void cutoff_handler(struct k_timer *timer);
static K_TIMER_DEFINE(cutoff, cutoff_handler, NULL);

// Charge each continuous run to the second it ENDS. Keep the current second
// and 60 previous ones so no charge expires early, even across a minute boundary.
#define WINDOW_SECONDS 60
static uint16_t used_ms[WINDOW_SECONDS + 1];
static int64_t last_second;

static void advance_window(int64_t now)
{
    int64_t second = now / 1000;
    if (second - last_second > WINDOW_SECONDS) {
        memset(used_ms, 0, sizeof(used_ms));
    } else {
        while (last_second < second) {
            used_ms[++last_second % ARRAY_SIZE(used_ms)] = 0;
        }
    }
    last_second = second;
}

static int stop_locked(void)
{
    int err = gpio_pin_set_dt(&haptic_pin, 0);
    k_timer_stop(&cutoff);
    if (err && gpio_pin_set_dt(&haptic_pin, 0)) {
        // A failed low write must never permit another start.
        enabled = false;
        if (gpio_pin_configure_dt(&haptic_pin, GPIO_OUTPUT_INACTIVE)) {
            k_timer_start(&cutoff, K_MSEC(100), K_NO_WAIT);
        }
    }
    if (off_at) {
        int64_t now = k_uptime_get();
        advance_window(now);
        used_ms[last_second % ARRAY_SIZE(used_ms)] += MIN(MAX(now - started_at, 1), MAX_HAPTIC_DURATION);
        off_at = 0;
    }
    return err;
}

// Independent of the system workqueue. Retriggers cannot move this deadline.
static void cutoff_handler(struct k_timer *timer)
{
    k_spinlock_key_t key = k_spin_lock(&haptic_lock);
    stop_locked();
    k_spin_unlock(&haptic_lock, key);
}

static void haptic_off_work_handler(struct k_work *work)
{
    k_spinlock_key_t key = k_spin_lock(&haptic_lock);
    // Work queued before a retrigger may still run after rescheduling.
    if (off_at && k_uptime_get() >= off_at) {
        stop_locked();
    }
    k_spin_unlock(&haptic_lock, key);
}

// BLE Service definitions
static ssize_t haptic_write_handler(struct bt_conn *conn,
                                    const struct bt_gatt_attr *attr,
                                    const void *buf,
                                    uint16_t len,
                                    uint16_t offset,
                                    uint8_t flags);

// Define a unique UUID for the Haptic Service
static struct bt_uuid_128 haptic_service_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0xCAB1AB95, 0x2EA5, 0x4F4D, 0xBB56, 0x874B72CFC984));
static struct bt_uuid_128 haptic_char_uuid =
    BT_UUID_INIT_128(BT_UUID_128_ENCODE(0xCAB1AB96, 0x2EA5, 0x4F4D, 0xBB56, 0x874B72CFC984));

// Define the Haptic GATT Service structure
static struct bt_gatt_attr haptic_attrs[] = {
    BT_GATT_PRIMARY_SERVICE(&haptic_service_uuid),
    BT_GATT_CHARACTERISTIC(&haptic_char_uuid.uuid,
                           BT_GATT_CHRC_WRITE,
                           BT_GATT_PERM_WRITE,
                           NULL,
                           haptic_write_handler,
                           NULL),
};

static struct bt_gatt_service haptic_service = BT_GATT_SERVICE(haptic_attrs);

// Haptic Write Handler
static ssize_t haptic_write_handler(struct bt_conn *conn,
                                    const struct bt_gatt_attr *attr,
                                    const void *buf,
                                    uint16_t len,
                                    uint16_t offset,
                                    uint8_t flags)
{
    if (len < 1) {
        LOG_WRN("Haptic write: Invalid length %d", len);
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_ATTRIBUTE_LEN);
    }

    uint8_t value = ((uint8_t *) buf)[0];
    LOG_INF("Haptic write received: value %d", value);

    // Map received value to haptic duration
    // 1 -> 100ms, 2 -> 300ms, 3 -> 500ms
    switch (value) {
    case 1:
        play_haptic_milli(100);
        break;
    case 2:
        play_haptic_milli(300);
        break;
    case 3:
        play_haptic_milli(500);
        break;
    default:
        LOG_WRN("Haptic write: Invalid value %d", value);
        return len;
    }

    return len;
}

// Public Functions

int haptic_init(void)
{
    if (!haptic_pin.port || !gpio_is_ready_dt(&haptic_pin)) {
        return -ENODEV;
    }

    k_work_init_delayable(&haptic_off_work, haptic_off_work_handler);
    k_spinlock_key_t key = k_spin_lock(&haptic_lock);
    int err = gpio_pin_configure_dt(&haptic_pin, GPIO_OUTPUT_INACTIVE);
    int off_err = stop_locked();
    enabled = !err && !off_err;
    k_spin_unlock(&haptic_lock, key);
    return err ? err : off_err;
}

void play_haptic_milli(uint32_t duration)
{
    k_spinlock_key_t key = k_spin_lock(&haptic_lock);
    if (!enabled) {
        goto out;
    }
    if (!duration) {
        stop_locked();
        goto out;
    }

    int64_t now = k_uptime_get();
    if (!off_at) {
        advance_window(now);
        int remaining = MAX_HAPTIC_DURATION;
        for (size_t i = 0; i < ARRAY_SIZE(used_ms); ++i) {
            remaining -= used_ms[i];
        }
        if (remaining <= 0) {
            goto out;
        }
        started_at = now;
        cutoff_at = now + remaining;
        k_timer_start(&cutoff, K_MSEC(remaining), K_NO_WAIT);
    }

    if (now >= cutoff_at) {
        stop_locked();
        goto out;
    }
    duration = MIN(duration, (uint32_t) (cutoff_at - now));
    off_at = now + duration;
    if (k_work_reschedule(&haptic_off_work, K_MSEC(duration)) <= 0 || gpio_pin_set_dt(&haptic_pin, 1)) {
        stop_locked();
        k_spin_unlock(&haptic_lock, key);
        LOG_ERR("Failed to arm or start haptic pulse");
        return;
    }
out:
    k_spin_unlock(&haptic_lock, key);
}

void register_haptic_service(void)
{
    int err = bt_gatt_service_register(&haptic_service);
    if (err) {
        LOG_ERR("Failed to register Haptic GATT service (err %d)", err);
    } else {
        LOG_INF("Haptic GATT service registered");
    }
}

void haptic_off(void)
{
    // Shutdown calls this before BLE teardown. Ignore late writes until init.
    k_spinlock_key_t key = k_spin_lock(&haptic_lock);
    enabled = false;
    if (haptic_pin.port && gpio_is_ready_dt(&haptic_pin)) {
        stop_locked();
    }
    k_spin_unlock(&haptic_lock, key);
}
