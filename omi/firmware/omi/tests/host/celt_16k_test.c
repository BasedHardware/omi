/* The 16 kHz front end (celt_16k.h) against the upstream 48 kHz path it replaces:
 * same transient decision on every frame, same average band levels, and it is really used. */
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>

#include "../../src/lib/core/lib/opus-1.2.1/celt_encoder.c"
#include "config.h"
#include "opus.h"

#define FRAMES 4000
#define N48 960
#define OV48 120

static unsigned rng = 1;
static int noise(int amp)
{
    rng = rng * 1103515245u + 12345u;
    return amp ? (int) ((rng >> 8) % (2 * amp + 1)) - amp : 0;
}

/* Voiced tones, noise bursts, clicks, clipping, near silence: a new kind every 10 frames. */
static opus_int16 sample(int n)
{
    int kind = n / 3200 % 8, t = n % 3200, v;
    switch (kind) {
    case 0:
        v = (int) (9000 * sin(n * 0.055) + 4000 * sin(n * 0.31) + 1500 * sin(n * 1.7));
        break;
    case 1:
        v = noise(12000) * (t % 1100 < 90);
        break;
    case 2:
        v = t % 777 ? 0 : 30000;
        break;
    case 3:
        v = (n / 38) & 1 ? 32767 : -32768;
        break;
    case 4:
        v = noise(2);
        break;
    case 5:
        v = noise(32767);
        break;
    case 6:
        v = (int) (12000 * sin(n * 0.0004 * t));
        break;
    default:
        v = 0;
    }
    return (opus_int16) v;
}

int main(void)
{
    const CELTMode *mode = opus_custom_mode_create(48000, N48, NULL);
    static celt_16k_mem mem;
    static celt_sig in48[N48 + OV48], in16[N16 + OVERLAP16], f48[N48], f16[N48];
    static unsigned char packet[400];
    celt_sig pre_mem = 0;
    int transients = 0;
    double worst = 0, p48[2][17] = {{0}}, p16[2][17] = {{0}};
    assert(mode && mode->mdct.n == 1920);
    for (int f = 0; f < FRAMES; f++) {
        opus_val16 pcm[N16], tf48 = 0, tf16 = 0;
        int chan = 0, weak = 0, is48, is16 = 0;
        for (int i = 0; i < N16; i++)
            pcm[i] = sample(f * N16 + i);
        celt_preemphasis(pcm, in48 + OV48, N48, 1, 3, mode->preemph, &pre_mem, 0);
        is48 = transient_analysis(in48, N48 + OV48, 1, &tf48, &chan, 0, &weak);
        front_end_16k(pcm, in16, mode->preemph[0], &mem, &tf16, &is16);
        assert(is48 == is16 && tf48 == tf16);
        transients += is16;
        for (int sb = 0; sb <= 8; sb += 8) {
            celt_ener e48[21], e16[21];
            compute_mdcts(mode, sb, in48, f48, 1, 1, 3, 3, 0);
            compute_mdcts_16k(sb, in16, f16, 0);
            compute_band_energies(mode, f48, e48, 17, 1, 3, 0);
            compute_band_energies(mode, f16, e16, 17, 1, 3, 0);
            /* The two transforms sample the signal at different phases, so single frames
             * differ; the average over steady noise must not. */
            if (f / 10 % 8 == 5 && f % 10 >= 2)
                for (int b = 0; b < 17; b++) {
                    p48[!!sb][b] += (double) e48[b] * e48[b];
                    p16[!!sb][b] += (double) e16[b] * e16[b];
                }
        }
        memmove(in48, in48 + N48, OV48 * sizeof(*in48));
    }
    for (int b = 0; b < 34; b++) {
        double d = fabs(10 * log10(p16[b / 17][b % 17] / p48[b / 17][b % 17]));
        worst = d > worst ? d : worst;
    }
    printf("transients %d of %d frames, all identical; band level worst %.2f dB\n", transients, FRAMES, worst);
    assert(transients > FRAMES / 20 && transients < FRAMES * 19 / 20);
    assert(worst < 0.5);

    /* The firmware's own settings must take this path: only it leaves a sample history here. */
    assert(CODEC_PACKAGE_SAMPLES == N16 && CODEC_OPUS_COMPLEXITY >= 1 && CODEC_OPUS_COMPLEXITY < 5);
    CELTEncoder *st = calloc(1, celt_encoder_get_size(1));
    assert(st && celt_encoder_init(st, 16000, 1, 0) == OPUS_OK);
    opus_custom_encoder_ctl(st, CELT_SET_SIGNALLING(0));
    opus_custom_encoder_ctl(st, CELT_SET_END_BAND(17));
    opus_custom_encoder_ctl(st, OPUS_SET_COMPLEXITY(CODEC_OPUS_COMPLEXITY));
    opus_val16 pcm[N16];
    for (int i = 0; i < N16; i++)
        pcm[i] = sample(i);
    assert(celt_encode_with_ec(st, pcm, N16, packet, 80, NULL) > 0);
    assert(!memcmp(((celt_16k_mem *) (st->in_mem + OV48))->pcm, pcm + N16 - OVERLAP16, sizeof(mem.pcm)));
    free(st);
    puts("celt_16k: OK");
    return 0;
}
