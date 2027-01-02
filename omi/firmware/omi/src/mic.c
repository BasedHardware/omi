/*
 * Copyright (c) 2023 Omi Inc.
 *
 * SPDX-License-Identifier: Apache-2.0
 */

#include "lib/core/mic.h"

#include <nrfx_pdm.h>
#include <zephyr/audio/dmic.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/sys/atomic.h>

#include "diagnostics.h"
#include "lib/core/config.h"
#include "lib/core/end_checkpoint.h"
#include "lib/core/mic_aad_fsm.h"
#include "lib/core/settings.h"

#ifdef CONFIG_OMI_ENABLE_T5838_AAD
#include <zephyr/devicetree.h>
#include <zephyr/drivers/gpio.h>
#include <zephyr/sys/atomic.h>

#include "sd_card.h"
#include "storage.h"
#include "t5838_aad.h"
#include "transport.h"
#endif

LOG_MODULE_REGISTER(mic, CONFIG_LOG_DEFAULT_LEVEL);

#define MAX_SAMPLE_RATE 16000
#define SAMPLE_BIT_WIDTH 16
#define BYTES_PER_SAMPLE sizeof(int16_t)
#define CHANNELS 2

/* Milliseconds to wait for a block to be read. */
#define READ_TIMEOUT 1000

/* One DMA block per Opus frame, so a PDM STARTED event identifies its capture boundary. */
#define BLOCK_SIZE(number_of_channels) (BYTES_PER_SAMPLE * CODEC_PACKAGE_SAMPLES * number_of_channels)

/* Driver will allocate blocks from this slab to receive audio data into them.
 * Application, after getting a given block from the driver and processing its
 * data, needs to free that block.
 */
#define MAX_BLOCK_SIZE BLOCK_SIZE(2)
#define BLOCK_COUNT 20

K_MEM_SLAB_DEFINE_STATIC(mem_slab, MAX_BLOCK_SIZE, BLOCK_COUNT, 4);

/* NCS 2.9's nrfx driver makes a software request to prime the first DMA
 * buffer, then requests its successor on each hardware STARTED interrupt.
 * Record the released slab's ordinal before Zephyr enqueues it for dmic_read.
 * A blocked mic thread therefore cannot move a tap to a different frame. */
static nrfx_pdm_event_handler_t dmic_event;
static struct capture_cursor cursor;
static uint32_t slab_frames[BLOCK_COUNT];

static size_t slab_index(void *buffer)
{
    return ((uint8_t *) buffer - (uint8_t *) mem_slab.buffer) / MAX_BLOCK_SIZE;
}

static void capture_event(const nrfx_pdm_evt_t *event)
{
    if (event->buffer_released) {
        slab_frames[slab_index(event->buffer_released)] = capture_at_tap(&cursor, false);
    }
    capture_pdm_request(&cursor, event->buffer_requested);
    dmic_event(event);
}

nrfx_err_t __real_nrfx_pdm_init(const nrfx_pdm_t *, const nrfx_pdm_config_t *, nrfx_pdm_event_handler_t);
nrfx_err_t
__wrap_nrfx_pdm_init(const nrfx_pdm_t *instance, const nrfx_pdm_config_t *config, nrfx_pdm_event_handler_t handler)
{
    dmic_event = handler;
    return __real_nrfx_pdm_init(instance, config, capture_event);
}

uint32_t mic_capture_frame(void)
{
    /* Called with interrupts masked. A STARTED edge may already be
     * latched while its ISR is pending; use the hardware boundary then. */
    return capture_at_tap(&cursor,
                          nrf_pdm_event_check((NRF_PDM_Type *) DT_REG_ADDR(DT_ALIAS(dmic0)), NRF_PDM_EVENT_STARTED));
}

static const struct device *dmic_dev;
static volatile mix_handler callback_func = NULL;
static volatile bool mic_running = false;
static struct omi_mic_aad_fsm mic_aad_fsm;
static struct k_spinlock mic_aad_lock;

/* Cooperative pause and event-driven resume (eliminates 10 Hz AAD-sleep poll). */
static K_SEM_DEFINE(mic_stopped_sem, 0, 1);
static K_SEM_DEFINE(mic_resume_sem, 0, 1);
static atomic_t mic_stop_req = ATOMIC_INIT(0);

#define MAX_FRAMES CODEC_PACKAGE_SAMPLES
static int16_t mono_buffer[MAX_FRAMES];

#ifdef CONFIG_OMI_ENABLE_T5838_AAD
/*
 * Hardware AAD (T5838): during silence the mic is clocked into AAD sleep
 * (PDM off, ~20uA) and its WAKE pin (P1.02, active-HIGH) resumes it on sound.
 * Owned here since it shares the PDM peripheral and CLK pin.
 */
extern bool is_connected; /* from main.c: keep SD up while a phone can sync */

static const struct gpio_dt_spec aad_wake = GPIO_DT_SPEC_GET_OR(DT_NODELABEL(pdm_wake_pin), gpios, {0});
static struct gpio_callback aad_wake_cb;

#define AAD_THREAD_STACK_SIZE 1024
#define AAD_THREAD_PRIORITY 5
static K_THREAD_STACK_DEFINE(aad_stack, AAD_THREAD_STACK_SIZE);
static struct k_thread aad_thread_data;
static bool aad_thread_started; /* aad_thread_data is a live thread */
static K_SEM_DEFINE(aad_sem, 0, 1);
#define AAD_PDM_SETTLE_MS 20

static atomic_t aad_wake_pending = ATOMIC_INIT(0); /* WAKE edge seen by ISR */
static atomic_t aad_in_sleep = ATOMIC_INIT(0);     /* mic is in hardware AAD sleep */
static atomic_t aad_req_sleep = ATOMIC_INIT(0);    /* silence timer asked to sleep */
static int64_t aad_last_voice_ms;

static void aad_track_silence(const int16_t *buf, size_t n);
static int aad_hw_start(void);
#endif

static inline void
interleaved_stereo_to_mono(const int16_t *restrict interleaved, size_t frames, int16_t *restrict mono_out)
{
    /* Mix L and R channels directly from interleaved format: L0, R0, L1, R1, ... */
    for (size_t i = 0, j = 0; i < frames; ++i, j += 2) {
        int32_t left = (int32_t) interleaved[j + 0];
        int32_t right = (int32_t) interleaved[j + 1];
        int32_t sum = left + right;
        sum >>= 1; /* divide by 2 to avoid clipping */
        if (sum > 32767)
            sum = 32767;
        if (sum < -32768)
            sum = -32768;
        mono_out[i] = (int16_t) sum;
    }
}

static void process_audio_buffer(void *buffer, uint32_t size)
{
    /* size is total interleaved stereo size: frames * 2ch * 2bytes */
    __ASSERT_NO_MSG((size % (BYTES_PER_SAMPLE * CHANNELS)) == 0);
    size_t frames = size / (BYTES_PER_SAMPLE * CHANNELS);
    int16_t *inter = (int16_t *) buffer;

    /* Verify we don't exceed static buffer size */
    if (frames != MAX_FRAMES) {
        omi_diagnostics_inc_mic_overrun();
        LOG_ERR("Frame count %zu differs from MAX_FRAMES %d", frames, MAX_FRAMES);
        k_mem_slab_free(&mem_slab, buffer);
        return;
    }

    interleaved_stereo_to_mono(inter, frames, mono_buffer);

#ifdef CONFIG_OMI_ENABLE_T5838_AAD
    aad_track_silence(mono_buffer, frames);
#endif

    if (callback_func) {
        callback_func(mono_buffer, slab_frames[slab_index(buffer)]);
    }

    k_mem_slab_free(&mem_slab, buffer);
}

static void mic_thread_function(void *p1, void *p2, void *p3)
{
    ARG_UNUSED(p1);
    ARG_UNUSED(p2);
    ARG_UNUSED(p3);

    while (true) {
        if (!mic_running) {
            (void) k_sem_take(&mic_resume_sem, K_FOREVER);
            continue;
        }

        void *buffer = NULL;
        uint32_t size = 0;
        int ret = dmic_read(dmic_dev, 0, &buffer, &size, READ_TIMEOUT);

        /* Cooperative pause: honour a stop request here, between reads, so the
         * STOP never interrupts an in-flight dmic_read. */
        if (atomic_get(&mic_stop_req)) {
            if (ret == 0 && buffer) {
                k_mem_slab_free(&mem_slab, buffer);
            }
            (void) dmic_trigger(dmic_dev, DMIC_TRIGGER_STOP);
            mic_running = false;
            atomic_clear(&mic_stop_req);
            k_sem_give(&mic_stopped_sem);
            continue;
        }

        if (ret < 0) {
            LOG_ERR("Read failed: %d", ret);
            continue;
        }

        LOG_DBG("Got buffer %p of %u bytes", buffer, size);
        process_audio_buffer(buffer, size);
    }
}

#define MIC_THREAD_STACK_SIZE 2048
#define MIC_THREAD_PRIORITY 5
K_THREAD_DEFINE(mic_thread_id,
                MIC_THREAD_STACK_SIZE,
                mic_thread_function,
                NULL,
                NULL,
                NULL,
                MIC_THREAD_PRIORITY,
                0,
                -1);

int mic_start()
{
    int ret;

    dmic_dev = DEVICE_DT_GET(DT_ALIAS(dmic0));
    if (!device_is_ready(dmic_dev)) {
        LOG_ERR("%s is not ready", dmic_dev->name);
        return -ENODEV;
    }

#ifdef CONFIG_OMI_ENABLE_T5838_AAD
    /* Power the mic 1.8V rail (and level-shifter VCCA) before starting the PDM. */
    ret = t5838_aad_init();
    if (ret) {
        /* The T5838 init powers the 1.8V mic rail (and level-shifter VCCA). If it
         * fails the PDM mic is unpowered and would capture silence/noise, so
         * propagate the error — main() reports a mic failure rather than booting
         * into a false-ready state. (Consistent with the #9048 "report not-ready
         * instead of false-ready" goal; aad_hw_start() below stays non-fatal.) */
        LOG_ERR("t5838 AAD init failed (%d): mic rail unpowered", ret);
        return ret;
    }
#endif

    struct pcm_stream_cfg stream = {
        .pcm_width = SAMPLE_BIT_WIDTH,
        .mem_slab = &mem_slab,
        .pcm_rate = MAX_SAMPLE_RATE,
        .block_size = BLOCK_SIZE(CHANNELS),
    };

    struct dmic_cfg cfg = {
        .io =
            {
                .min_pdm_clk_freq = 512000,
                .max_pdm_clk_freq = 3500000,
                .min_pdm_clk_dc = 48,
                .max_pdm_clk_dc = 52,
            },
        .streams = &stream,
        .channel =
            {
                .req_num_streams = 1,
                .req_num_chan = CHANNELS,
                .req_chan_map_lo =
                    dmic_build_channel_map(0, 0, PDM_CHAN_LEFT) | dmic_build_channel_map(1, 0, PDM_CHAN_RIGHT),
            },

    };

    LOG_INF("PCM output rate: %u, channels: %u", cfg.streams[0].pcm_rate, cfg.channel.req_num_chan);

    ret = dmic_configure(dmic_dev, &cfg);
    if (ret < 0) {
        LOG_ERR("Failed to configure the driver: %d", ret);
        return ret;
    }

    // Apply saved mic gain setting
    uint8_t saved_gain = app_settings_get_mic_gain();
    mic_set_gain(saved_gain);

    ret = dmic_trigger(dmic_dev, DMIC_TRIGGER_START);
    if (ret < 0) {
        LOG_ERR("START trigger failed: %d", ret);
        return ret;
    }

    {
        k_spinlock_key_t key = k_spin_lock(&mic_aad_lock);
#ifdef CONFIG_OMI_ENABLE_T5838_AAD
        omi_mic_aad_fsm_init(&mic_aad_fsm,
                             CONFIG_OMI_VAD_HOLD_MS,
                             60000U,
                             CONFIG_OMI_AAD_FALSE_WAKE_LIMIT,
                             CONFIG_OMI_AAD_FALSE_WAKE_RETRY_MIN * 60000U,
                             k_uptime_get());
#else
        omi_mic_aad_fsm_init(&mic_aad_fsm, 10000U, 60000U, 0U, 0U, k_uptime_get());
#endif
        (void) omi_mic_aad_on_started(&mic_aad_fsm, k_uptime_get());
        k_spin_unlock(&mic_aad_lock, key);
    }

    mic_running = true;
    k_sem_give(&mic_resume_sem);
    k_thread_start(mic_thread_id);

#ifdef CONFIG_OMI_ENABLE_T5838_AAD
    ret = aad_hw_start(); /* WAKE pin ISR + hardware-AAD thread */
    if (ret) {
        /* Non-fatal: the mic still records, it just won't power-save via AAD.
         * Log loudly so a broken AAD (device never sleeps) is diagnosable. */
        LOG_ERR("AAD start failed (%d): mic runs without hardware sleep", ret);
    }
#endif

    LOG_INF("Microphone started");
    return 0;
}

void set_mic_callback(mix_handler callback)
{
    callback_func = callback;
}

void mic_pause()
{
    if (!mic_running) {
        return;
    }
    LOG_INF("Pausing microphone");

    /* Request a clean stop and wait for the mic thread to finish its current
     * read, so no dmic_read is interrupted (avoids spurious -EAGAIN errors). */
    k_sem_reset(&mic_stopped_sem);
    atomic_set(&mic_stop_req, 1);
    if (k_sem_take(&mic_stopped_sem, K_MSEC(READ_TIMEOUT + 200)) != 0) {
        LOG_WRN("mic pause timed out; forcing stop");
        atomic_clear(&mic_stop_req);
        (void) dmic_trigger(dmic_dev, DMIC_TRIGGER_STOP);
        mic_running = false;
    }
}

static bool mic_resume_with_retry(void)
{
    if (mic_running) {
        return true;
    }
    for (int attempt = 0; attempt < 3; attempt++) {
        int ret = dmic_trigger(dmic_dev, DMIC_TRIGGER_START);
        if (ret == 0) {
            mic_running = true;
            k_sem_give(&mic_resume_sem);
            return true;
        }
        LOG_ERR("START trigger failed (attempt %d/3): %d", attempt + 1, ret);
        k_msleep(20);
    }
    return false;
}

void mic_resume()
{
    LOG_INF("Resuming microphone");
    (void) mic_resume_with_retry();
}

bool mic_is_running()
{
    return mic_running;
}

bool mic_in_aad_sleep(void)
{
#ifdef CONFIG_OMI_ENABLE_T5838_AAD
    k_spinlock_key_t key = k_spin_lock(&mic_aad_lock);
    bool sleeping = omi_mic_aad_is_sleeping(&mic_aad_fsm);
    k_spin_unlock(&mic_aad_lock, key);
    return sleeping;
#else
    return false;
#endif
}

#ifdef CONFIG_OMI_ENABLE_T5838_AAD

/* Force-disable the PDM hardware so the CLK/DIN pins revert to GPIO control.
 * dmic STOP alone does not reliably release the CLK pin for FAKE2C bit-banging. */
static void pdm_hw_disable(void)
{
#ifdef NRF_PDM0_S
    nrf_pdm_disable(NRF_PDM0_S);
#else
    nrf_pdm_disable(NRF_PDM0_NS);
#endif
}

static void aad_wake_irq(bool enable)
{
    gpio_pin_interrupt_configure_dt(&aad_wake, enable ? GPIO_INT_EDGE_RISING : GPIO_INT_DISABLE);
}

static void aad_wake_isr(const struct device *dev, struct gpio_callback *cb, uint32_t pins)
{
    ARG_UNUSED(dev);
    ARG_UNUSED(cb);
    ARG_UNUSED(pins);
    atomic_set(&aad_wake_pending, 1);
    k_sem_give(&aad_sem);
}

/* Drop the mic into T5838 hardware AAD sleep (aad thread context). */
static void enter_hw_aad(void)
{
    {
        k_spinlock_key_t key = k_spin_lock(&mic_aad_lock);
        bool ok = omi_mic_aad_begin_sleep(&mic_aad_fsm, storage_transfer_active(), k_uptime_get());
        k_spin_unlock(&mic_aad_lock, key);
        if (!ok) {
            return;
        }
    }

    aad_wake_irq(false); /* mask WAKE during config bit-bang */
    mic_pause();         /* stop PDM peripheral */
    k_msleep(AAD_PDM_SETTLE_MS);
    pdm_hw_disable(); /* fully release the CLK pin for bit-banging */
    int aad_err = t5838_aad_enter();
    if (!aad_err) {
        k_msleep(CONFIG_OMI_AAD_SETTLE_MS); /* settle noise floor; swallow entry transient */
    }

    /* Flush any partial packed offline record in pusher BEFORE asking SD to
     * power off, otherwise pusher's 1 s idle flush wakes ~150 ms later and
     * immediately powers SD right back on for the entire AAD sleep. */
    transport_flush_storage_pack();

    /* A failed pin handoff cannot arm acoustic wake. Reuse the immediate
     * wake and backoff path so PDM restarts even if WAKE stays low. */
    bool wake_high = aad_err || gpio_pin_get_dt(&aad_wake) != 0;
    {
        k_spinlock_key_t key = k_spin_lock(&mic_aad_lock);
        int64_t now = k_uptime_get();
        bool ok = omi_mic_aad_finish_sleep(&mic_aad_fsm, wake_high, now);
        bool now_off = now < mic_aad_fsm.aad_off_until_ms;
        k_spin_unlock(&mic_aad_lock, key);
        if (!ok) {
            /* Shutdown began during AAD entry: do not arm WAKE or touch SD. */
            return;
        }
        if (now_off) {
            LOG_WRN("AAD: WAKE high at entry %d times in a row; hardware AAD off for %d min",
                    CONFIG_OMI_AAD_FALSE_WAKE_LIMIT,
                    CONFIG_OMI_AAD_FALSE_WAKE_RETRY_MIN);
        }
    }
    atomic_set(&aad_in_sleep, 1);

    /* Coordinate SD idle power-off through sd_power_fsm (eliminates TOCTOU
     * against BLE connect/disconnect). */
    sd_notify_mic_sleep(true);

    atomic_clear(&aad_wake_pending);
    aad_wake_irq(true); /* arm: only real acoustic activity wakes now */

    /* If WAKE is already HIGH at arm time (sound during entry) the edge would be
     * missed -> wake immediately (with exponential hold backoff in mic_aad_fsm). */
    if (wake_high || gpio_pin_get_dt(&aad_wake)) {
        atomic_set(&aad_wake_pending, 1);
        k_sem_give(&aad_sem);
    }
    LOG_INF("AAD: hardware sleep (mic off)");
}

/* Bring the mic back online (aad thread context). */
static void exit_hw_aad(void)
{
    {
        k_spinlock_key_t key = k_spin_lock(&mic_aad_lock);
        bool ok = omi_mic_aad_begin_wake(&mic_aad_fsm);
        k_spin_unlock(&mic_aad_lock, key);
        if (!ok) {
            return;
        }
    }

    aad_wake_irq(false);
    t5838_aad_release_clk(); /* hand CLK back to the PDM peripheral */
    atomic_set(&aad_in_sleep, 0);
    sd_notify_mic_sleep(false);

    /* Keep retrying PDM restart with bounded sleeps until it succeeds or
     * shutdown transitions mic_aad_fsm out of WAKING, so a transient DMIC
     * start failure can never permanently kill capture. */
    for (;;) {
        bool started = mic_resume_with_retry();
        bool still_waking;
        {
            k_spinlock_key_t key = k_spin_lock(&mic_aad_lock);
            (void) omi_mic_aad_finish_wake(&mic_aad_fsm, started, k_uptime_get());
            still_waking = (mic_aad_fsm.state == OMI_MIC_WAKING);
            k_spin_unlock(&mic_aad_lock, key);
        }
        if (started) {
            LOG_INF("AAD: WAKE -> mic resumed");
            return;
        }
        if (!still_waking) {
            return;
        }
        LOG_ERR("AAD: WAKE failed to restart PDM; retrying in 500 ms");
        k_msleep(500);
    }
}

static void aad_thread_fn(void *p1, void *p2, void *p3)
{
    ARG_UNUSED(p1);
    ARG_UNUSED(p2);
    ARG_UNUSED(p3);

    while (1) {
        /* Block until signalled: both transitions give aad_sem (silence timer ->
         * sleep request, WAKE ISR -> wake). No periodic poll needed, so the thread
         * stays asleep and adds no idle CPU wakeups. */
        k_sem_take(&aad_sem, K_FOREVER);

        if (atomic_cas(&aad_req_sleep, 1, 0) && !mic_in_aad_sleep()) {
            enter_hw_aad();
        }

        if (atomic_cas(&aad_wake_pending, 1, 0)) {
            if (mic_in_aad_sleep()) {
                exit_hw_aad();
            }
        }
    }
}

/* Called per mic frame: track silence and request AAD sleep after a hold. */
static void aad_track_silence(const int16_t *buf, size_t n)
{
    /* Keep the 100-ms AAD decision window despite the smaller DMA blocks. */
    static uint32_t sum;
    static size_t samples;
    for (size_t i = 0; i < n; ++i) {
        int32_t sample = buf[i];
        sum += sample < 0 ? -sample : sample;
    }
    samples += n;
    if (samples < MAX_SAMPLE_RATE / 10) {
        return;
    }
    uint32_t average = sum / samples;
    sum = 0;
    samples = 0;
    int64_t now = k_uptime_get();

    /* omi_mic_aad_finish_wake() already re-bases last_voice_ms on wake; do NOT
     * treat a wake itself as detected voice, or exponential storm backoff is
     * erased on the very first quiet audio window after wake. */
    bool voice = (average >= CONFIG_OMI_VAD_ABS_THRESHOLD);
    bool should_sleep;
    {
        k_spinlock_key_t key = k_spin_lock(&mic_aad_lock);
        should_sleep = omi_mic_aad_on_audio_window(&mic_aad_fsm, voice, storage_transfer_active(), now);
        aad_last_voice_ms = mic_aad_fsm.last_voice_ms;
        k_spin_unlock(&mic_aad_lock, key);
    }

    if (should_sleep) {
        atomic_set(&aad_req_sleep, 1);
        k_sem_give(&aad_sem);
    }
}

static int aad_hw_start(void)
{
    /* t5838_aad_init() already ran in mic_start() (to power the rail before the
     * PDM was configured); don't re-init here. */
    int ret;
    if (!gpio_is_ready_dt(&aad_wake)) {
        LOG_ERR("AAD: WAKE gpio not ready");
        return -ENODEV;
    }
    ret = gpio_pin_configure_dt(&aad_wake, GPIO_INPUT | GPIO_PULL_DOWN);
    if (ret) {
        LOG_ERR("AAD: WAKE pin config failed (%d)", ret);
        return ret;
    }
    gpio_init_callback(&aad_wake_cb, aad_wake_isr, BIT(aad_wake.pin));
    ret = gpio_add_callback(aad_wake.port, &aad_wake_cb);
    if (ret) {
        LOG_ERR("AAD: WAKE callback failed (%d)", ret);
        return ret;
    }
    (void) gpio_pin_interrupt_configure_dt(&aad_wake, GPIO_INT_DISABLE); /* armed on first sleep */

    aad_last_voice_ms = k_uptime_get();
    k_thread_create(&aad_thread_data,
                    aad_stack,
                    K_THREAD_STACK_SIZEOF(aad_stack),
                    aad_thread_fn,
                    NULL,
                    NULL,
                    NULL,
                    AAD_THREAD_PRIORITY,
                    0,
                    K_NO_WAIT);
    k_thread_name_set(&aad_thread_data, "aad");
    aad_thread_started = true;
    LOG_INF("AAD (hardware) started: WAKE=P1.%d thr=%d hold=%dms settle=%dms",
            aad_wake.pin,
            CONFIG_OMI_VAD_ABS_THRESHOLD,
            CONFIG_OMI_VAD_HOLD_MS,
            CONFIG_OMI_AAD_SETTLE_MS);
    return 0;
}

#endif /* CONFIG_OMI_ENABLE_T5838_AAD */

void mic_off()
{
    {
        k_spinlock_key_t key = k_spin_lock(&mic_aad_lock);
        (void) omi_mic_aad_begin_stop(&mic_aad_fsm);
        k_spin_unlock(&mic_aad_lock, key);
    }

#ifdef CONFIG_OMI_ENABLE_T5838_AAD
    /* Stop the AAD worker FIRST so it cannot race into exit_hw_aad()/mic_resume()
     * while we are shutting down the mic thread and power rail. */
    aad_wake_irq(false);
    if (aad_thread_started) {
        k_thread_abort(&aad_thread_data);
        aad_thread_started = false;
    }
    atomic_set(&aad_in_sleep, 0);
#endif

    if (mic_running) {
        mic_pause();
    }
    k_thread_abort(mic_thread_id);
    if (dmic_dev) {
        (void) dmic_trigger(dmic_dev, DMIC_TRIGGER_STOP);
    }

#ifdef CONFIG_OMI_ENABLE_T5838_AAD
    /* t5838_aad_power(false) disconnects THSEL/PDMCLK before cutting 1.8 V rail. */
    t5838_aad_power(false);
#endif

    {
        k_spinlock_key_t key = k_spin_lock(&mic_aad_lock);
        omi_mic_aad_finish_stop(&mic_aad_fsm);
        k_spin_unlock(&mic_aad_lock, key);
    }
    LOG_INF("Microphone stopped");
}

void mic_on()
{
    if (!mic_running) {
#ifdef CONFIG_OMI_ENABLE_T5838_AAD
        /* Restore the mic/level-shifter rail in case a prior mic_off() cut it,
         * so capture works again after an off/on cycle. */
        t5838_aad_power(true);
        k_msleep(AAD_PDM_SETTLE_MS);
#endif
        int ret = dmic_trigger(dmic_dev, DMIC_TRIGGER_START);
        if (ret < 0) {
            LOG_ERR("START trigger failed: %d", ret);
            return;
        }

        mic_running = true;
        k_thread_start(mic_thread_id);

        LOG_INF("Microphone restarted");
    }
}

void mic_set_gain(uint8_t gain_level)
{
    // Map gain level (0-8) to hardware values
    static const uint8_t gain_map[9] = {
        0x00, // Level 0: mute
        0x14, // Level 1: -20dB
        0x1E, // Level 2: -10dB
        0x28, // Level 3: +0dB
        0x2E, // Level 4: +6dB
        0x32, // Level 5: +10dB
        0x3C, // Level 6: +20dB (default)
        0x46, // Level 7: +30dB
        0x50  // Level 8: +40dB
    };

    // Clamp to valid level range
    if (gain_level > 8) {
        gain_level = 8;
    }

    uint8_t hw_gain = gain_map[gain_level];

    LOG_INF("Setting mic gain to level %u (0x%02x)", gain_level, hw_gain);

#ifdef NRF_PDM0_S
    nrf_pdm_gain_set(NRF_PDM0_S, hw_gain, hw_gain);
#else
    nrf_pdm_gain_set(NRF_PDM0_NS, hw_gain, hw_gain);
#endif
}
