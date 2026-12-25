#include "battery.h"

#include <zephyr/drivers/gpio.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>

#include "diagnostics.h"
#include "lib/core/battery_guard.h"
#include "lib/core/battery_soc.h"

LOG_MODULE_REGISTER(battery, CONFIG_LOG_DEFAULT_LEVEL);

static const struct gpio_dt_spec chg_pin = GPIO_DT_SPEC_GET(DT_NODELABEL(bat_chg_pin), gpios);
static const struct gpio_dt_spec vin_pin = GPIO_DT_SPEC_GET_OR(DT_NODELABEL(vin_detect_pin), gpios, {0});
static struct gpio_callback chg_cb, vin_cb;
static bool has_vin;
static bool stopped;
static struct k_spinlock pin_lock;
static K_MUTEX_DEFINE(sample_lock);
static int vin = -1, chg = -1;
static uint32_t generation;
static int64_t stable_since;
static struct battery_soc soc;

#define CHARGE_DEBOUNCE_MS 150
#define CHARGE_RETRY_MS 250
static int (*charge_listener)(bool active);
static bool charge_retried;
static void charge_work_handler(struct k_work *work);
static K_WORK_DELAYABLE_DEFINE(charge_work, charge_work_handler);

/* Called with pin_lock held. Either GPIO edge invalidates an in-flight ADC
 * burst, even if a short pulse has returned to its previous level. */
static void refresh_pins(bool edge)
{
    int v = has_vin ? gpio_pin_get_dt(&vin_pin) : -1;
    int c = gpio_pin_get_dt(&chg_pin);
    if (edge || v != vin || c != chg) {
        generation++;
        stable_since = k_uptime_get();
        if (charge_listener) {
            charge_retried = false;
            k_work_reschedule(&charge_work, K_MSEC(CHARGE_DEBOUNCE_MS));
        }
    }
    if ((vin > 0 && v == 0) || (v < 0 && chg == 0 && c > 0)) {
        /* A whole undock/redock may occur between periodic samples. */
        soc = (struct battery_soc){0};
    }
    vin = v;
    chg = c;
    omi_diagnostics_set_charging(c < 0 ? UINT8_MAX : (c == 0));
}

void battery_set_charging_listener(int (*listener)(bool active))
{
    k_spinlock_key_t key = k_spin_lock(&pin_lock);
    charge_listener = listener;
    if (!listener) {
        k_work_cancel_delayable(&charge_work);
    }
    k_spin_unlock(&pin_lock, key);
}

/* Both the periodic fallback and the edge worker must respect the last bounce.
 * Never hold the GPIO lock across Bluetooth calls or report an unreadable pin as unplugged. */
void battery_publish_charging(void)
{
    k_spinlock_key_t key = k_spin_lock(&pin_lock);
    int (*listener)(bool) = charge_listener;
    uint32_t before = generation;
    bool active = chg == 0;
    bool ready = chg >= 0 && k_uptime_get() - stable_since >= CHARGE_DEBOUNCE_MS;
    k_spin_unlock(&pin_lock, key);

    if (listener && ready && listener(active)) {
        key = k_spin_lock(&pin_lock);
        if (charge_listener == listener && before == generation && !charge_retried) {
            charge_retried = true;
            k_work_reschedule(&charge_work, K_MSEC(CHARGE_RETRY_MS));
        }
        k_spin_unlock(&pin_lock, key);
    }
}

static void charge_work_handler(struct k_work *work)
{
    /* Recheck a missed edge or a failed GPIO read before publishing. */
    k_spinlock_key_t key = k_spin_lock(&pin_lock);
    if (charge_listener) {
        refresh_pins(false);
    }
    k_spin_unlock(&pin_lock, key);
    battery_publish_charging();
}

static void on_edge(const struct device *dev, struct gpio_callback *cb, uint32_t pins)
{
    k_spinlock_key_t key = k_spin_lock(&pin_lock);
    refresh_pins(true);
    k_spin_unlock(&pin_lock, key);
}

static int watch(const struct gpio_dt_spec *pin, struct gpio_callback *cb)
{
    gpio_init_callback(cb, on_edge, BIT(pin->pin));
    int rc = gpio_add_callback(pin->port, cb);
    return rc ? rc : gpio_pin_interrupt_configure_dt(pin, GPIO_INT_EDGE_BOTH);
}

int battery_init(void)
{
    int rc = battery_adc_init();
    if (!rc) {
        rc = gpio_pin_configure_dt(&chg_pin, GPIO_INPUT | GPIO_PULL_UP);
    }
    if (rc) {
        return rc;
    }
    has_vin = vin_pin.port && device_is_ready(vin_pin.port) && gpio_pin_configure_dt(&vin_pin, GPIO_INPUT) == 0;
    if (has_vin && watch(&vin_pin, &vin_cb)) {
        LOG_WRN("VIN interrupt unavailable; polling dock state");
    }
    rc = watch(&chg_pin, &chg_cb);
    (void) battery_power_present();
    return rc;
}

void battery_prepare_system_off(void)
{
    k_mutex_lock(&sample_lock, K_FOREVER);
    stopped = true;
    /* Only the final dock/button armer owns System OFF wake. In particular,
     * /CHG must not wake a depleted unit as the charger starts or terminates. */
    (void) gpio_pin_interrupt_configure_dt(&chg_pin, GPIO_INT_DISABLE);
    if (has_vin) {
        (void) gpio_pin_interrupt_configure_dt(&vin_pin, GPIO_INT_DISABLE);
    }
    k_mutex_unlock(&sample_lock);
}

bool battery_charging_active(void)
{
    k_spinlock_key_t key = k_spin_lock(&pin_lock);
    bool active = chg == 0;
    k_spin_unlock(&pin_lock, key);
    return active;
}

bool battery_charge_complete(void)
{
    k_spinlock_key_t key = k_spin_lock(&pin_lock);
    bool full = vin > 0 && chg > 0 && soc.phase == BATTERY_CHARGE_COMPLETE;
    k_spin_unlock(&pin_lock, key);
    return full;
}

bool battery_power_present(void)
{
    k_spinlock_key_t key = k_spin_lock(&pin_lock);
    refresh_pins(false);
    bool result = battery_external_power(vin, chg);
    k_spin_unlock(&pin_lock, key);
    return result;
}

int battery_sample_read(struct battery_reading *reading)
{
    k_mutex_lock(&sample_lock, K_FOREVER);
    if (stopped) {
        k_mutex_unlock(&sample_lock);
        return -ESHUTDOWN;
    }
    k_spinlock_key_t key = k_spin_lock(&pin_lock);
    refresh_pins(false);
    uint32_t before = generation;
    k_spin_unlock(&pin_lock, key);

    int rc = battery_adc_read(&reading->mv);
    key = k_spin_lock(&pin_lock);
    refresh_pins(false);
    if (!rc && generation != before) {
        rc = -EAGAIN;
    }
    if (!rc) {
        int64_t now = k_uptime_get();
        reading->external_power = battery_external_power(vin, chg);
        reading->percent = battery_soc_update(&soc, reading->mv, vin, chg, now - stable_since, now);
    }
    k_spin_unlock(&pin_lock, key);
    k_mutex_unlock(&sample_lock);
    return rc;
}

bool battery_boot_critical(void)
{
    struct battery_critical_guard guard = {0};
    for (unsigned i = 0; i < BATTERY_CRITICAL_SAMPLES; ++i) {
        struct battery_reading reading;
        if (battery_power_present() || battery_sample_read(&reading) || reading.external_power ||
            reading.mv >= BATTERY_CRITICAL_MV) {
            return false;
        }
        if (battery_critical_should_shutdown(&guard, reading.mv, false)) {
            return !battery_power_present();
        }
        k_msleep(20);
    }
    return false;
}
