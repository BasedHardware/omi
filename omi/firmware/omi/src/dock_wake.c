#include "dock_wake.h"

#include <hal/nrf_reset.h>

enum dock_wake_action dock_wake_classify(const struct dock_wake_capture *cap)
{
    if (!cap) {
        return DOCK_WAKE_ACTION_NORMAL_BOOT;
    }
    /* Only a pure System OFF wake qualifies. POR (0), pin/U9 reset, watchdog,
     * software reset, lockup, or mixed reset flags always use normal boot /
     * recovery arbitration. */
    if (cap->reset_reason != NRF_RESET_RESETREAS_OFF_MASK) {
        return DOCK_WAKE_ACTION_NORMAL_BOOT;
    }
    if (cap->has_pending_recovery) {
        return DOCK_WAKE_ACTION_NORMAL_BOOT;
    }
    /* Button press (or simultaneous button + dock) always wins. */
    if (cap->button_latched) {
        return DOCK_WAKE_ACTION_NORMAL_BOOT;
    }
    /* Missing or ambiguous VIN latch falls back safely to normal boot. */
    if (!cap->vin_latched) {
        return DOCK_WAKE_ACTION_NORMAL_BOOT;
    }
    if (cap->prev_vin_arm == DOCK_WAKE_ARM_HIGH) {
        return DOCK_WAKE_ACTION_SHOW_ACK;
    }
    if (cap->prev_vin_arm == DOCK_WAKE_ARM_LOW) {
        return DOCK_WAKE_ACTION_SILENT_REARM;
    }
    return DOCK_WAKE_ACTION_NORMAL_BOOT;
}

enum dock_wake_arm_mode dock_wake_next_arm(bool button_held, bool vin_valid, bool vin_high)
{
    /* A jammed button wakes on release only; never arm VIN so a dock transition
     * cannot turn a stuck button into a held-button SAFE gesture. */
    if (button_held || !vin_valid) {
        return DOCK_WAKE_ARM_NONE;
    }
    return vin_high ? DOCK_WAKE_ARM_LOW : DOCK_WAKE_ARM_HIGH;
}

#ifndef OMI_DOCK_WAKE_HOST

#include <errno.h>
#include <zephyr/device.h>
#include <zephyr/devicetree.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/irq.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/sys/poweroff.h>
#ifndef CONFIG_OMI_NATIVE_SIM
#include <nrfx.h>
#endif

#include "lib/core/led.h"
#include "lib/core/sd_card.h"
#include "nrf7002_park.h"
#include "safe_mode.h"
#include "wdog_facade.h"

LOG_MODULE_REGISTER(dock_wake, CONFIG_LOG_DEFAULT_LEVEL);

#define DOCK_WAKE_POLL_MS 20U
#define DOCK_WAKE_STABLE_MS 100U
#define DOCK_WAKE_DEBOUNCE_MAX_MS 500U
#define DOCK_WAKE_ACK_MS 300U
#define DOCK_WAKE_LED_DUTY_PCT 10U

static const struct gpio_dt_spec usr_btn = GPIO_DT_SPEC_GET(DT_NODELABEL(usr_btn), gpios);
static const struct gpio_dt_spec vin_pin = GPIO_DT_SPEC_GET_OR(DT_NODELABEL(vin_detect_pin), gpios, {0});

static struct dock_wake_capture captured;
static enum dock_wake_action early_action = DOCK_WAKE_ACTION_NORMAL_BOOT;

static bool vin_pin_available(void)
{
    return vin_pin.port != NULL && device_is_ready(vin_pin.port);
}

#ifndef CONFIG_OMI_NATIVE_SIM
static enum dock_wake_arm_mode read_hw_vin_sense(void)
{
    uint32_t cnf = NRF_P1->PIN_CNF[vin_pin.pin];
    uint32_t sense = (cnf & GPIO_PIN_CNF_SENSE_Msk) >> GPIO_PIN_CNF_SENSE_Pos;
    if (sense == GPIO_PIN_CNF_SENSE_High) {
        return DOCK_WAKE_ARM_HIGH;
    }
    if (sense == GPIO_PIN_CNF_SENSE_Low) {
        return DOCK_WAKE_ARM_LOW;
    }
    return DOCK_WAKE_ARM_NONE;
}

static void clear_hw_owned_latches(void)
{
    /* Write-1-to-clear only our owned pins after SENSE is disabled. */
    NRF_P0->LATCH = BIT(usr_btn.pin);
    NRF_P1->LATCH = BIT(vin_pin.pin);
}
#endif

bool dock_wake_early_capture(uint32_t reset_reason, bool has_pending_recovery)
{
    captured.reset_reason = reset_reason;
    captured.has_pending_recovery = has_pending_recovery;
#ifdef CONFIG_OMI_NATIVE_SIM
    omi_sim_dock_wake_capture(&captured);
#else
    captured.button_latched = (NRF_P0->LATCH & BIT(usr_btn.pin)) != 0U;
    captured.vin_latched = (NRF_P1->LATCH & BIT(vin_pin.pin)) != 0U;
    captured.prev_vin_arm = read_hw_vin_sense();
#endif
    early_action = dock_wake_classify(&captured);
    return early_action != DOCK_WAKE_ACTION_NORMAL_BOOT;
}

/* Sample VIN for a bounded stability window while polling usr_btn.
 * Sets *promoted=true if usr_btn is pressed during the wait.
 * Returns true if VIN stabilized; *vin_high holds the stable level. */
static bool debounce_vin(bool *vin_high, bool *promoted)
{
    *promoted = false;
    *vin_high = false;

    if (!vin_pin_available()) {
        return false;
    }
    if (gpio_pin_configure_dt(&vin_pin, GPIO_INPUT) < 0) {
        return false;
    }

    int last = gpio_pin_get_dt(&vin_pin);
    if (last < 0) {
        return false;
    }
    uint32_t stable_ms = 0;
    for (uint32_t elapsed = 0; elapsed < DOCK_WAKE_DEBOUNCE_MAX_MS; elapsed += DOCK_WAKE_POLL_MS) {
        watchdog_feed();
        if (gpio_pin_get_dt(&usr_btn) > 0) {
            *promoted = true;
            return false;
        }
        int cur = gpio_pin_get_dt(&vin_pin);
        if (cur < 0) {
            return false;
        }
        if (cur == last) {
            stable_ms += DOCK_WAKE_POLL_MS;
            if (stable_ms >= DOCK_WAKE_STABLE_MS) {
                *vin_high = cur > 0;
                return true;
            }
        } else {
            last = cur;
            stable_ms = 0;
        }
        k_msleep(DOCK_WAKE_POLL_MS);
    }

    int final_val = gpio_pin_get_dt(&vin_pin);
    if (final_val < 0) {
        return false;
    }
    *vin_high = final_val > 0;
    return false;
}

static int enter_system_off_with_vin(bool button_still_held, bool vin_valid, bool vin_high)
{
    enum dock_wake_arm_mode vin_arm = dock_wake_next_arm(button_still_held, vin_valid, vin_high);

    nrf7002_park_power_down();
    unsigned int key = irq_lock();

    /* Re-sample button under irq_lock() to close the race window in both
     * directions (a fresh press or a release after the caller's sample). */
    int btn_val = gpio_pin_get_dt(&usr_btn);
    if (btn_val >= 0) {
        button_still_held = (btn_val > 0);
        vin_arm = dock_wake_next_arm(button_still_held, vin_valid, vin_high);
    }

    /* Disable obsolete senses before clearing owned latch bits. */
    (void) gpio_pin_interrupt_configure_dt(&usr_btn, GPIO_INT_DISABLE);
    if (vin_pin_available()) {
        (void) gpio_pin_interrupt_configure_dt(&vin_pin, GPIO_INT_DISABLE);
    }

#ifndef CONFIG_OMI_NATIVE_SIM
    clear_hw_owned_latches();
#endif

    /* Arm button wake first; if this fails, never commit to System OFF. */
    int rc = gpio_pin_interrupt_configure_dt(&usr_btn, button_still_held ? GPIO_INT_LEVEL_HIGH : GPIO_INT_LEVEL_LOW);
    if (rc < 0) {
        irq_unlock(key);
        LOG_ERR("Could not configure usr_btn GPIO interrupt (%d)", rc);
        return rc;
    }

    /* Arm VIN wake if selected; on failure, degrade cleanly to button-only. */
    if (vin_arm != DOCK_WAKE_ARM_NONE) {
        if (!vin_pin_available() || gpio_pin_configure_dt(&vin_pin, GPIO_INPUT) < 0) {
            vin_arm = DOCK_WAKE_ARM_NONE;
        } else {
            int vrc = gpio_pin_interrupt_configure_dt(
                &vin_pin, vin_arm == DOCK_WAKE_ARM_HIGH ? GPIO_INT_LEVEL_HIGH : GPIO_INT_LEVEL_LOW);
            if (vrc < 0) {
                (void) gpio_pin_interrupt_configure_dt(&vin_pin, GPIO_INT_DISABLE);
                vin_arm = DOCK_WAKE_ARM_NONE;
            }
        }
    }

#ifdef CONFIG_OMI_NATIVE_SIM
    omi_sim_dock_wake_record_arm(vin_arm, button_still_held);
#endif

    sys_poweroff();
    /* Unreachable. */
    irq_unlock(key);
    return 0;
}

int dock_wake_enter_system_off(bool button_still_held)
{
    bool vin_valid = false;
    bool vin_high = false;

    if (!button_still_held && vin_pin_available() && gpio_pin_configure_dt(&vin_pin, GPIO_INPUT) == 0) {
        int val = gpio_pin_get_dt(&vin_pin);
        if (val >= 0) {
            vin_valid = true;
            vin_high = val > 0;
        }
    }

    return enter_system_off_with_vin(button_still_held, vin_valid, vin_high);
}

static bool play_dock_ack(void)
{
    if (led_start() != 0) {
        return false;
    }
#ifdef CONFIG_OMI_NATIVE_SIM
    omi_sim_dock_wake_record_ack(DOCK_WAKE_LED_DUTY_PCT, DOCK_WAKE_ACK_MS);
#endif
    set_led_pwm(LED_GREEN, DOCK_WAKE_LED_DUTY_PCT);

    bool promoted = false;
    for (uint32_t elapsed = 0; elapsed < DOCK_WAKE_ACK_MS; elapsed += DOCK_WAKE_POLL_MS) {
        watchdog_feed();
        if (gpio_pin_get_dt(&usr_btn) > 0) {
            promoted = true;
            break;
        }
        k_msleep(DOCK_WAKE_POLL_MS);
    }
    led_off();
    return promoted;
}

bool dock_wake_handle_boot(void)
{
    if (early_action == DOCK_WAKE_ACTION_NORMAL_BOOT) {
        return false;
    }

    if (!device_is_ready(usr_btn.port) || gpio_pin_configure_dt(&usr_btn, GPIO_INPUT) < 0) {
        safe_mode_apply_deferred_early_boot();
        return false;
    }

    /* Button always has priority over dock indication. */
    if (gpio_pin_get_dt(&usr_btn) > 0) {
        safe_mode_apply_deferred_early_boot();
        return false;
    }

    bool vin_high = false;
    bool promoted = false;
    bool vin_stable = debounce_vin(&vin_high, &promoted);
    if (promoted) {
        safe_mode_apply_deferred_early_boot();
        return false;
    }

    if (early_action == DOCK_WAKE_ACTION_SHOW_ACK && vin_stable && vin_high) {
        printk("Dock wake: showing brief charging acknowledgment\n");
        if (play_dock_ack()) {
            safe_mode_apply_deferred_early_boot();
            return false;
        }
    } else if (early_action == DOCK_WAKE_ACTION_SILENT_REARM) {
        printk("Dock wake: silent undock re-arm\n");
    } else {
        printk("Dock wake: VIN unstable or absent, returning to System OFF\n");
    }

    /* Terminal path: quiet SD/SPI3 rails before returning to System OFF. */
    app_sd_power_off_electrical();

    /* Re-sample VIN once after LED/SD teardown if previously stable. */
    bool final_vin_valid = vin_stable;
    bool final_vin_high = vin_high;
    if (vin_stable && vin_pin_available()) {
        int cur = gpio_pin_get_dt(&vin_pin);
        if (cur >= 0) {
            final_vin_high = cur > 0;
        } else {
            final_vin_valid = false;
        }
    }

    if (enter_system_off_with_vin(false, final_vin_valid, final_vin_high) < 0) {
        safe_mode_apply_deferred_early_boot();
        return false;
    }

    return true;
}

#endif /* OMI_DOCK_WAKE_HOST */
