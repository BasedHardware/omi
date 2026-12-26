/* Host wrapper: the firmware's vendored Opus, its config.h and its real 440-byte packer. */
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "../../src/lib/core/custody.h"
#include "../../src/lib/core/lib/opus-1.2.1/config.h"
#include "../../src/lib/core/lib/opus-1.2.1/opus.h"

#define FRAME CODEC_PACKAGE_SAMPLES
#define STRIDE (CODEC_OUTPUT_MAX_BYTES)
#define RECORD 440

/* The compiled-in firmware settings, so tests compare against config.h and not a copy. */
void sweep_defaults(int32_t out[5])
{
    out[0] = CODEC_OPUS_APPLICATION;
    out[1] = CODEC_OPUS_BITRATE;
    out[2] = CODEC_OPUS_COMPLEXITY;
    out[3] = CONFIG_OPUS_MODE;
    out[4] = opus_encoder_get_size(1);
}

/* Same init and controls, in the same order, as codec_start() in codec.c. */
int sweep_encode(int app,
                 int bitrate,
                 int complexity,
                 int dtx,
                 const int16_t *pcm,
                 int frames,
                 uint8_t *out,
                 uint16_t *len)
{
    int err = 0;
    OpusEncoder *st = malloc((size_t) opus_encoder_get_size(1));
    if (!st || (err = opus_encoder_init(st, 16000, 1, app)) != OPUS_OK) {
        free(st);
        return err ? err : OPUS_ALLOC_FAIL;
    }
    err |= opus_encoder_ctl(st, OPUS_SET_BITRATE(bitrate));
    err |= opus_encoder_ctl(st, OPUS_SET_VBR(CODEC_OPUS_VBR));
    err |= opus_encoder_ctl(st, OPUS_SET_VBR_CONSTRAINT(0));
    err |= opus_encoder_ctl(st, OPUS_SET_COMPLEXITY(complexity));
    err |= opus_encoder_ctl(st, OPUS_SET_SIGNAL(OPUS_SIGNAL_VOICE));
    err |= opus_encoder_ctl(st, OPUS_SET_LSB_DEPTH(16));
    err |= opus_encoder_ctl(st, OPUS_SET_DTX(dtx));
    err |= opus_encoder_ctl(st, OPUS_SET_INBAND_FEC(0));
    err |= opus_encoder_ctl(st, OPUS_SET_PACKET_LOSS_PERC(0));
    for (int i = 0; i < frames && !err; i++) {
        int n = opus_encode(st, pcm + i * FRAME, FRAME, out + i * STRIDE, STRIDE);
        if (n < 0) {
            err = n;
        }
        len[i] = (uint16_t) n;
    }
    free(st);
    return err;
}

/* Pack frames with the production packer; returns the record count. */
int sweep_pack(const uint8_t *frames, const uint16_t *len, int count, uint8_t *records)
{
    static uint8_t buf[RECORD];
    omi_live_pack_t pack;
    uint32_t session;
    uint16_t boundary;
    int n = 0;
    omi_live_pack_init(&pack, buf, RECORD);
    for (int i = 0; i < count; i++) {
        n += omi_live_pack_frame(
            &pack, frames + i * STRIDE, len[i], 1, (uint16_t) i, records + n * RECORD, &session, &boundary);
    }
    n += omi_live_pack_flush(&pack, records + n * RECORD, &session, &boundary);
    return n;
}
