#include <host.h>
#include <stdio.h>
#define GPIO_OUTPUT_LOW 16
#define GPIO_DISCONNECTED 0
#define ADC_GAIN_1_3 3
#define ADC_REF_INTERNAL 1
#define ADC_ACQ_TIME(unit, n) (n)
#define NRF_SAADC_INPUT_AIN0 1
#define MAX(a, b) ((a) > (b) ? (a) : (b))
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
struct adc_channel_cfg {
    int gain, reference, acquisition_time, channel_id, input_positive;
};
struct adc_sequence_options {
    int extra_samplings;
};
struct adc_sequence {
    int channels, resolution;
    bool calibrate;
    int16_t *buffer;
    size_t buffer_size;
    const struct adc_sequence_options *options;
};
struct k_poll_signal {
    int result;
    unsigned int raised;
};
struct k_poll_event {
    struct k_poll_signal *signal;
};
#define K_POLL_EVENT_INITIALIZER(t, m, s) {.signal = (s)}
int64_t test_now;
static int fixture_mv = 1265, offset_step, submissions, calibrations, completion_error;
static bool stall;
static int device_init(const struct device *d)
{
    (void) d;
    return 0;
}
static void k_poll_signal_init(struct k_poll_signal *s)
{
    *s = (struct k_poll_signal){0};
}
static void k_poll_signal_reset(struct k_poll_signal *s)
{
    s->raised = 0;
}
static void k_poll_signal_check(struct k_poll_signal *s, unsigned *raised, int *result)
{
    *raised = s->raised;
    *result = s->result;
}
static int adc_channel_setup(const struct device *d, const struct adc_channel_cfg *c)
{
    assert(d && c->gain == 3 && c->acquisition_time == 40 && c->input_positive == NRF_SAADC_INPUT_AIN0);
    return 0;
}
static int adc_ref_internal(const struct device *d)
{
    (void) d;
    return 600;
}
static int adc_raw_to_millivolts(int ref, int gain, int resolution, int32_t *raw)
{
    assert(ref == 600 && gain == 3 && resolution == 12 && *raw == fixture_mv);
    return 0; /* Host fixtures are already in ADC-pin millivolts. */
}
static int adc_read_async(const struct device *d, const struct adc_sequence *seq, struct k_poll_signal *s)
{
    assert(d && seq->channels == 1 && seq->resolution == 12);
    ++submissions;
    if (seq->calibrate) {
        assert(!seq->options);
        ++calibrations;
    } else {
        assert(seq->options && seq->options->extra_samplings == 5);
        /* Each calibration leaves a different offset; together they cancel. */
        int mv = fixture_mv + (calibrations % 2 ? offset_step : -offset_step);
        int16_t raw[] = {4095, mv + 4, mv - 17, mv + 8, mv, mv - 1};
        assert(seq->buffer_size == sizeof(raw));
        for (int i = 0; i < 6; i++)
            seq->buffer[i] = raw[i];
    }
    s->raised = !stall;
    s->result = completion_error;
    return 0;
}
static int k_poll(struct k_poll_event *ev, int n, int timeout)
{
    assert(n == 1 && timeout > 0 && timeout <= 25);
    return ev->signal->raised ? 0 : -EAGAIN;
}
#include "../../src/battery_adc.c"

int main(void)
{
    uint16_t mv = 0;
    assert(battery_adc_init() == 0 && battery_adc_read(&mv) == 0);
    assert(mv == 3800 && calibrations == 8 && submissions == 16 && test_now == 2);
    fixture_mv = 1398;
    offset_step = 5;
    assert(battery_adc_read(&mv) == 0 && mv == 4200 && calibrations == 16);
    stall = true;
    assert(battery_adc_read(&mv) == -ETIMEDOUT && calibrations == 17);
    int previous = submissions;
    assert(battery_adc_read(&mv) == -ETIMEDOUT && submissions == previous);
    done.raised = 1;
    stall = false;
    completion_error = -EIO;
    assert(battery_adc_read(&mv) == -EIO && calibrations == 18);
    completion_error = 0;
    assert(battery_adc_read(&mv) == 0 && mv == 4200 && calibrations == 26);
    puts("SAADC setup, divider scale, median, calibration averaging, late completion and retry passed");
}
