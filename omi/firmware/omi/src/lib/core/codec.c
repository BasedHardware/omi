#include "codec.h"

#include <string.h>
#include <zephyr/kernel.h>
#include <zephyr/logging/log.h>
#include <zephyr/sys/ring_buffer.h>

#include "config.h"
#include "diagnostics.h"
#include "utils.h"
#ifdef CODEC_OPUS
#include "lib/opus-1.2.1/opus.h"
#endif

LOG_MODULE_REGISTER(codec, CONFIG_LOG_DEFAULT_LEVEL);

//
// Output
//

static volatile codec_callback _callback = NULL;

void set_codec_callback(codec_callback callback)
{
    _callback = callback;
}

//
// Input
//

struct pcm_frame {
    uint32_t frame;
    int16_t samples[CODEC_PACKAGE_SAMPLES];
};
static uint8_t pcm_storage[sizeof(struct pcm_frame) * (AUDIO_BUFFER_SAMPLES / CODEC_PACKAGE_SAMPLES)];
static struct ring_buf pcm_queue;
K_SEM_DEFINE(codec_data_sem, 0, 1);
static struct pcm_frame input;    // sole producer: mic thread
static struct pcm_frame encoding; // sole consumer: codec thread

int codec_receive_pcm(int16_t *data, uint32_t frame)
{
    if (ring_buf_space_get(&pcm_queue) < sizeof(input)) {
        omi_diagnostics_inc_mic_overrun();
        return -1;
    }
    input.frame = frame;
    memcpy(input.samples, data, sizeof(input.samples));
    ring_buf_put(&pcm_queue, (uint8_t *) &input, sizeof(input));
    k_sem_give(&codec_data_sem);
    return 0;
}

uint8_t codec_output_bytes[CODEC_OUTPUT_MAX_BYTES];
#ifdef CONFIG_OMI_CODEC_OPUS_SILK
/* SILK used 22028 bytes in the Cortex-M33 emulation (tools/codec_sweep/m33). */
#define CODEC_STACK_SIZE 26000
#else
#define CODEC_STACK_SIZE 19000
#endif
K_THREAD_STACK_DEFINE(codec_stack, CODEC_STACK_SIZE);
static struct k_thread codec_thread;
uint16_t execute_codec();

#if CODEC_OPUS
/* CONFIG_OPUS_MODE_CELT/HYBRID were never defined, so both former #if branches
 * matched and the hybrid size always won. Keep that size; codec_start() checks
 * it against opus_encoder_get_size() at runtime. */
#define OPUS_ENCODER_SIZE 10916
__ALIGN(4)
static uint8_t m_opus_encoder[OPUS_ENCODER_SIZE];
static OpusEncoder *const m_opus_state = (OpusEncoder *) m_opus_encoder;
#endif

void codec_entry()
{

    uint16_t output_size;
    while (1) {
        k_sem_take(&codec_data_sem, K_FOREVER);
        while (ring_buf_size_get(&pcm_queue) >= sizeof(encoding)) {
            ring_buf_get(&pcm_queue, (uint8_t *) &encoding, sizeof(encoding));
            output_size = execute_codec();
            if (_callback && output_size) {
                _callback(codec_output_bytes, output_size, encoding.frame);
            }
        }
    }
}

int codec_start()
{

// OPUS
#if CODEC_OPUS
    int opus_size = opus_encoder_get_size(1);
    LOG_WRN("Opus encoder needs %d bytes, buffer %u", opus_size, (unsigned) sizeof(m_opus_encoder));
    ASSERT_TRUE(opus_size > 0 && (size_t) opus_size <= sizeof(m_opus_encoder));
    ASSERT_TRUE(opus_encoder_init(m_opus_state, 16000, 1, CODEC_OPUS_APPLICATION) == OPUS_OK);
    ASSERT_TRUE(opus_encoder_ctl(m_opus_state, OPUS_SET_BITRATE(CODEC_OPUS_BITRATE)) == OPUS_OK);
    ASSERT_TRUE(opus_encoder_ctl(m_opus_state, OPUS_SET_VBR(CODEC_OPUS_VBR)) == OPUS_OK);
    ASSERT_TRUE(opus_encoder_ctl(m_opus_state, OPUS_SET_VBR_CONSTRAINT(0)) == OPUS_OK);
    ASSERT_TRUE(opus_encoder_ctl(m_opus_state, OPUS_SET_COMPLEXITY(CODEC_OPUS_COMPLEXITY)) == OPUS_OK);
    ASSERT_TRUE(opus_encoder_ctl(m_opus_state, OPUS_SET_SIGNAL(OPUS_SIGNAL_VOICE)) == OPUS_OK);
    ASSERT_TRUE(opus_encoder_ctl(m_opus_state, OPUS_SET_LSB_DEPTH(16)) == OPUS_OK);
    ASSERT_TRUE(opus_encoder_ctl(m_opus_state, OPUS_SET_DTX(0)) == OPUS_OK);
    ASSERT_TRUE(opus_encoder_ctl(m_opus_state, OPUS_SET_INBAND_FEC(0)) == OPUS_OK);
    ASSERT_TRUE(opus_encoder_ctl(m_opus_state, OPUS_SET_PACKET_LOSS_PERC(0)) == OPUS_OK);
#endif

    // Thread
    ring_buf_init(&pcm_queue, sizeof(pcm_storage), pcm_storage);
    k_thread_create(&codec_thread,
                    codec_stack,
                    K_THREAD_STACK_SIZEOF(codec_stack),
                    (k_thread_entry_t) codec_entry,
                    NULL,
                    NULL,
                    NULL,
                    K_PRIO_PREEMPT(7),
                    0,
                    K_NO_WAIT);

    // Success
    return 0;
}

//
// Opus codec
//

#if CODEC_OPUS

uint16_t execute_codec()
{
    opus_int32 size = opus_encode(
        m_opus_state, encoding.samples, CODEC_PACKAGE_SAMPLES, codec_output_bytes, sizeof(codec_output_bytes));
    if (size < 0) {
        LOG_WRN("Opus encoding failed: %d", size);
        return 0;
    }
    LOG_DBG("Opus encoding success: %i", size);
    return size;
}

#endif
