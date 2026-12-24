#include "lib/core/haptic.h"

#include <zephyr/bluetooth/gatt.h>
#include <zephyr/bluetooth/uuid.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>

LOG_MODULE_REGISTER(haptic, CONFIG_LOG_DEFAULT_LEVEL);

#define MAX_HAPTIC_DURATION 5000
#define HAPTIC_PULSE_MS 100
#define HAPTIC_PULSE_GAP_MS 100

static const struct gpio_dt_spec haptic_pin = GPIO_DT_SPEC_GET_OR(DT_NODELABEL(motor_pin), gpios, {0});

// Haptic Off Work Item
static struct k_work_delayable haptic_off_work;
static uint8_t haptic_pulses_left;
static bool haptic_in_gap;

static void haptic_cancel_pattern(void)
{
    haptic_pulses_left = 0;
    haptic_in_gap = false;
}

static int haptic_drive_on(void)
{
    int err = gpio_pin_configure_dt(&haptic_pin, GPIO_OUTPUT);
    if (err) {
        LOG_ERR("Failed to configure haptic pin for output (err %d)", err);
        return err;
    }
    gpio_pin_set_dt(&haptic_pin, 1);
    return 0;
}

// Work handler to turn off haptic motor, then continue a pulse pattern if needed
static void haptic_off_work_handler(struct k_work *work)
{
    (void) work;

    if (haptic_in_gap) {
        haptic_in_gap = false;
        if (haptic_pulses_left == 0) {
            return;
        }
        haptic_pulses_left--;
        if (haptic_drive_on() == 0) {
            k_work_schedule(&haptic_off_work, K_MSEC(HAPTIC_PULSE_MS));
        }
        return;
    }

    haptic_off();
    LOG_INF("Haptic turned off by work handler");
    if (haptic_pulses_left > 0) {
        haptic_in_gap = true;
        k_work_schedule(&haptic_off_work, K_MSEC(HAPTIC_PULSE_GAP_MS));
    }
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
    if (!gpio_is_ready_dt(&haptic_pin)) {
        LOG_ERR("Haptic GPIO device %s is not ready", haptic_pin.port->name);
        return -ENODEV;
    }

    // Initialize the delayable work item
    k_work_init_delayable(&haptic_off_work, haptic_off_work_handler);

    LOG_INF("Haptic system initialized");
    return 0;
}

void play_haptic_milli(uint32_t duration)
{
    if (!gpio_is_ready_dt(&haptic_pin)) {
        LOG_ERR("Haptic GPIO device not ready");
        return;
    }

    // Cancel any pending off work before proceeding
    k_work_cancel_delayable(&haptic_off_work);
    haptic_cancel_pattern();

    if (duration == 0) {
        // If duration is 0, ensure the pin is off and we are done.
        gpio_pin_set_dt(&haptic_pin, 0);
        LOG_INF("Haptic explicitly stopped (duration 0)");
        return;
    }

    // Configure GPIO pin just before turning it on
    int err = haptic_drive_on();
    if (err) {
        return;
    }

    if (duration > MAX_HAPTIC_DURATION) {
        LOG_WRN("Requested haptic duration %u exceeds max %d, capping.", duration, MAX_HAPTIC_DURATION);
        duration = MAX_HAPTIC_DURATION;
    }

    LOG_INF("Playing haptic for %u ms", duration);
    // Schedule the work item to turn the haptic off after the duration
    k_work_schedule(&haptic_off_work, K_MSEC(duration));
}

void play_haptic_pulses(uint8_t pulses)
{
    if (!gpio_is_ready_dt(&haptic_pin)) {
        LOG_ERR("Haptic GPIO device not ready");
        return;
    }

    k_work_cancel_delayable(&haptic_off_work);
    haptic_cancel_pattern();

    if (pulses == 0) {
        gpio_pin_set_dt(&haptic_pin, 0);
        return;
    }

    haptic_pulses_left = (uint8_t) (pulses - 1U);
    if (haptic_drive_on() == 0) {
        LOG_INF("Playing haptic pulses: %u", pulses);
        k_work_schedule(&haptic_off_work, K_MSEC(HAPTIC_PULSE_MS));
    }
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

void haptic_off()
{
    gpio_pin_set_dt(&haptic_pin, 0);
}
