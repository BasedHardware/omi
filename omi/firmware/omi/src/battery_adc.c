#include <hal/nrf_saadc.h>
#include <zephyr/device.h>
#include <zephyr/drivers/adc.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/kernel.h>

#include "battery.h"

static const struct device *const adc = DEVICE_DT_GET(DT_NODELABEL(adc));
static const struct gpio_dt_spec enable = GPIO_DT_SPEC_GET(DT_NODELABEL(bat_read_pin), gpios);
static const struct adc_channel_cfg channel = {
    .gain = ADC_GAIN_1_3,
    .reference = ADC_REF_INTERNAL,
    .acquisition_time = ADC_ACQ_TIME(ADC_ACQ_TIME_MICROSECONDS, 40),
    .channel_id = 0,
    .input_positive = NRF_SAADC_INPUT_AIN0,
};

#define CALIBRATION_ROUNDS 8

/* A timed-out Zephyr async read can still own its buffer and signal. Keep
 * both alive and do not submit another conversion until completion. Only
 * battery.c's serialized sampler calls this boundary. */
static struct k_poll_signal done;
static bool pending;
static int16_t samples[6];

int battery_adc_init(void)
{
    int rc = device_is_ready(adc) ? 0 : device_init(adc);
    if (!rc) {
        rc = gpio_pin_configure_dt(&enable, GPIO_DISCONNECTED);
    }
    k_poll_signal_init(&done);
    return rc ? rc : adc_channel_setup(adc, &channel);
}

static int convert(struct adc_sequence *seq)
{
    if (pending) {
        unsigned int finished;
        int result;
        k_poll_signal_check(&done, &finished, &result);
        if (!finished) {
            return -ETIMEDOUT;
        }
        pending = false;
    }
    k_poll_signal_reset(&done);
    int rc = adc_read_async(adc, seq, &done);
    if (rc) {
        return rc;
    }
    pending = true;
    struct k_poll_event event = K_POLL_EVENT_INITIALIZER(K_POLL_TYPE_SIGNAL, K_POLL_MODE_NOTIFY_ONLY, &done);
    rc = k_poll(&event, 1, K_MSEC(25));
    if (rc) {
        return rc == -EAGAIN ? -ETIMEDOUT : rc;
    }
    pending = false;
    return done.result;
}

/* Discard the first conversion; take the median of the next five. */
static int16_t burst_median(void)
{
    for (size_t i = 2; i < ARRAY_SIZE(samples); i++) {
        int16_t value = samples[i];
        size_t j = i;
        while (j > 1 && samples[j - 1] > value) {
            samples[j] = samples[j - 1];
            j--;
        }
        samples[j] = value;
    }
    return samples[3];
}

int battery_adc_read(uint16_t *mv)
{
    int rc = gpio_pin_configure_dt(&enable, GPIO_OUTPUT_LOW);
    if (rc) {
        return rc;
    }
    /* R9 goes to VBAT, R10 to P0.06. AIN0 sees ~333 kOhm and no
     * populated shunt capacitor; allow switch settling before acquisition. */
    k_msleep(2);
    static const struct adc_sequence_options burst = {.extra_samplings = ARRAY_SIZE(samples) - 1};
    struct adc_sequence seq = {
        .channels = BIT(0),
        .buffer = samples,
        .buffer_size = sizeof(samples),
        .resolution = 12,
    };
    /* One offset calibration lands anywhere in a ~30 mV VBAT window, so a
     * single one shifts every later reading. Calibrate before each burst and
     * average the bursts instead of trusting one offset. */
    int32_t sum = 0;
    for (size_t round = 0; !rc && round < CALIBRATION_ROUNDS; round++) {
        /* Calibrate one throwaway conversion, not every extra sampling. */
        seq.calibrate = true;
        seq.options = NULL;
        rc = convert(&seq);
        if (!rc) {
            seq.calibrate = false;
            seq.options = &burst;
            rc = convert(&seq);
        }
        if (!rc) {
            sum += burst_median();
        }
    }
    int restore = gpio_pin_configure_dt(&enable, GPIO_DISCONNECTED);
    if (rc || restore) {
        return rc ? rc : restore;
    }
    int32_t pin_mv = (sum + CALIBRATION_ROUNDS / 2) / CALIBRATION_ROUNDS;
    rc = adc_raw_to_millivolts(adc_ref_internal(adc), ADC_GAIN_1_3, 12, &pin_mv);
    if (!rc) {
        *mv = (MAX(pin_mv, 0) * 1499 + 249) / 499;
    }
    return rc;
}
