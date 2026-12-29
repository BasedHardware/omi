/*
 * LED dimming from the 32 kHz clock.
 *
 * The status LED is lit all day. PWM0 needs the 16 MHz clock for as long as a
 * dimmed LED is on, which keeps the app core out of its lowest sleep state.
 * RTC0 runs from the 32 kHz crystal that is always on: COMPARE0 starts every
 * period and turns the active LEDs on, COMPARE1..3 turn each one off. All of it
 * goes through DPPI and GPIOTE, so the CPU is not involved.
 *
 * Zephyr's nordic,nrf-sw-pwm does the same with one DPPI channel per LED, but an
 * nRF53 event publishes to one channel only, so it cannot dim two LEDs at once.
 */
#include "lib/core/led.h"

#include <hal/nrf_gpio.h>
#include <hal/nrf_gpiote.h>
#include <hal/nrf_rtc.h>
#include <nrfx_dppi.h>
#include <nrfx_gpiote.h>
#include <zephyr/logging/log.h>

#include "lib/core/settings.h"
#include "lib/core/utils.h"

LOG_MODULE_REGISTER(led, CONFIG_LOG_DEFAULT_LEVEL);

#define LED_COUNT 3
#define LED_PERIOD_TICKS 128U /* 3.9 ms, 256 Hz */
/* The RTC raises no COMPARE event for a compare value of 0 after CLEAR, so a
 * one-tick pulse would never end. */
#define LED_MIN_TICKS 2U

/* Indexed by led_color_t. The LEDs are active low. */
static const uint32_t led_pin[LED_COUNT] = {
    [LED_RED] = NRF_DT_GPIOS_TO_PSEL(DT_NODELABEL(led_red_pin), gpios),
    [LED_GREEN] = NRF_DT_GPIOS_TO_PSEL(DT_NODELABEL(led_green_pin), gpios),
    [LED_BLUE] = NRF_DT_GPIOS_TO_PSEL(DT_NODELABEL(led_blue_pin), gpios),
};
static const nrfx_gpiote_t gpiote = NRFX_GPIOTE_INSTANCE(0);
static uint8_t led_channel[LED_COUNT];
static uint8_t led_ticks[LED_COUNT];
static bool led_ready;
static struct k_spinlock led_lock;

int led_start()
{
    if (led_ready) {
        return 0;
    }

    nrfx_dppi_t dppi = NRFX_DPPI_INSTANCE(0);
    uint8_t period_start;
    uint8_t pulse_end;

    ASSERT_TRUE(nrfx_dppi_channel_alloc(&dppi, &period_start) == NRFX_SUCCESS);
    nrf_rtc_prescaler_set(NRF_RTC0, 0);
    nrf_rtc_cc_set(NRF_RTC0, 0, LED_PERIOD_TICKS - 1);
    nrf_rtc_publish_set(NRF_RTC0, NRF_RTC_EVENT_COMPARE_0, period_start);
    nrf_rtc_subscribe_set(NRF_RTC0, NRF_RTC_TASK_CLEAR, period_start);
    nrf_rtc_event_enable(NRF_RTC0, NRF_RTC_INT_COMPARE0_MASK);

    for (int i = 0; i < LED_COUNT; i++) {
        nrf_gpio_pin_set(led_pin[i]);
        nrf_gpio_cfg_output(led_pin[i]);

        ASSERT_TRUE(nrfx_dppi_channel_alloc(&dppi, &pulse_end) == NRFX_SUCCESS);
        ASSERT_TRUE(nrfx_gpiote_channel_alloc(&gpiote, &led_channel[i]) == NRFX_SUCCESS);
        nrf_rtc_publish_set(NRF_RTC0, nrf_rtc_compare_event_get(1 + i), pulse_end);
        nrf_rtc_event_enable(NRF_RTC0, NRF_RTC_INT_COMPARE1_MASK << i);
        nrf_gpiote_subscribe_set(gpiote.p_reg, nrf_gpiote_set_task_get(led_channel[i]), pulse_end);
        nrf_gpiote_subscribe_set(gpiote.p_reg, nrf_gpiote_clr_task_get(led_channel[i]), period_start);
        ASSERT_TRUE(nrfx_dppi_channel_enable(&dppi, pulse_end) == NRFX_SUCCESS);
    }
    ASSERT_TRUE(nrfx_dppi_channel_enable(&dppi, period_start) == NRFX_SUCCESS);

    led_ready = true;
    LOG_INF("LEDs started");
    return 0;
}

static bool is_dimmed(uint8_t ticks)
{
    return ticks > 0 && ticks < LED_PERIOD_TICKS;
}

void set_led_pwm(led_color_t color, uint8_t level)
{
    if (!led_ready || (unsigned int) color >= LED_COUNT) {
        LOG_ERR("LED not ready or invalid color");
        return;
    }

    /* Any level above zero stays visible. */
    uint8_t ticks = level == 0 ? 0 : MAX(LED_MIN_TICKS, LED_PERIOD_TICKS * MIN(level, 100) / 100);
    k_spinlock_key_t key = k_spin_lock(&led_lock);

    if (ticks != led_ticks[color]) {
        if (is_dimmed(ticks)) {
            nrf_rtc_cc_set(NRF_RTC0, 1 + color, ticks - 1);
            if (!is_dimmed(led_ticks[color])) {
                nrf_gpiote_task_configure(gpiote.p_reg,
                                          led_channel[color],
                                          led_pin[color],
                                          NRF_GPIOTE_POLARITY_TOGGLE,
                                          NRF_GPIOTE_INITIAL_VALUE_HIGH);
                nrf_gpiote_task_enable(gpiote.p_reg, led_channel[color]);
            }
        } else {
            nrf_gpio_pin_write(led_pin[color], ticks == 0);
            nrf_gpiote_te_default(gpiote.p_reg, led_channel[color]);
        }
        led_ticks[color] = ticks;

        bool run = is_dimmed(led_ticks[LED_RED]) || is_dimmed(led_ticks[LED_GREEN]) || is_dimmed(led_ticks[LED_BLUE]);
        nrf_rtc_task_trigger(NRF_RTC0, run ? NRF_RTC_TASK_START : NRF_RTC_TASK_STOP);
    }

    k_spin_unlock(&led_lock, key);
}

void set_led_red(bool on)
{
    set_led_pwm(LED_RED, on ? app_settings_get_dim_ratio() : 0);
}

void set_led_green(bool on)
{
    set_led_pwm(LED_GREEN, on ? app_settings_get_dim_ratio() : 0);
}

void set_led_blue(bool on)
{
    set_led_pwm(LED_BLUE, on ? app_settings_get_dim_ratio() : 0);
}

void led_off(void)
{
    set_led_red(false);
    k_msleep(10);
    set_led_green(false);
    k_msleep(10);
    set_led_blue(false);
}
