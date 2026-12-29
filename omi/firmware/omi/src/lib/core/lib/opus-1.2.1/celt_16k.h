/* 16 kHz front end for the CELT encoder (Omi addition, not part of upstream Opus).
 *
 * Upstream runs 16 kHz input as 48 kHz with two zeros after every sample, then throws
 * away the spectrum above 8 kHz. Here the same bins come from a transform of the 320 real
 * samples: a sample placed at 3n+1 of the 48 kHz grid makes the 48 kHz MDCT with window[3n+1]
 * equal to a 16 kHz MDCT. The bitstream, the bands and the decoder are unchanged.
 *
 * - Transient detection gives exactly the upstream decision.
 * - Pre-emphasis runs at 16 kHz with a filter that matches the magnitude of the 48 kHz one
 *   within 0.17 dB up to 8 kHz (0.03 dB rms).
 */
#ifndef CELT_16K_H
#define CELT_16K_H

#include "_kiss_fft_guts.h"
#include "celt_16k_tables.h"

#define N16 320        /* samples and coefficients per 20 ms */
#define OVERLAP16 40
#define UPSAMPLE16 3

static const kiss_fft_state fft_state160 = {
   160, 26214, 7, -1, {5, 32, 4, 8, 2, 4, 4, 1, 0, 0, 0, 0, 0, 0, 0, 0}, fft_bitrev160, fft_twiddles160, NULL,
};
static const kiss_fft_state fft_state20 = {
   20, 26214, 4, 3, {5, 4, 4, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0}, fft_bitrev20, fft_twiddles160, NULL,
};
static const mdct_lookup mdct640 = {640, 0, {&fft_state160, NULL, NULL, NULL}, mdct_twiddles640};
static const mdct_lookup mdct80 = {80, 0, {&fft_state20, NULL, NULL, NULL}, mdct_twiddles80};

/* What the front end keeps between frames. Lives in the unused prefilter memory. */
typedef struct {
   opus_int16 pcm[OVERLAP16];   /* last input samples */
   celt_sig in[OVERLAP16];      /* the same samples after pre-emphasis */
   opus_int32 x1, x2;
   celt_sig y1, y2;
} celt_16k_mem;

/* pcm and in hold OVERLAP16 old samples followed by N16 new ones. */
static void preemphasis_16k(const opus_int16 * OPUS_RESTRICT pcm, celt_sig * OPUS_RESTRICT in, celt_16k_mem *mem)
{
   int i;
   opus_int32 x1 = mem->x1, x2 = mem->x2;
   celt_sig y1 = mem->y1, y2 = mem->y2;
   for (i=OVERLAP16;i<OVERLAP16+N16;i++)
   {
      opus_int32 x = pcm[i];
      /* Q15 taps on Q0 samples give Q15, the signal is Q12. */
      celt_sig y = SHR32(MULT16_16(14467, x) - MULT16_16(580, x1) - MULT16_16(5035, x2), 15-SIG_SHIFT)
            - MULT16_32_Q15(23975, y1) - MULT16_32_Q15(2137, y2);
      in[i] = y;
      x2 = x1;
      x1 = x;
      y2 = y1;
      y1 = y;
   }
   mem->x1 = x1;
   mem->x2 = x2;
   mem->y1 = y1;
   mem->y2 = y2;
}

/* transient_analysis() for C==1 on the zero-stuffed signal, with the same result.
 * Every input sample s stands for three filter inputs: s, -coef*s and 0. */
static int transient_analysis_16k(const opus_int16 * OPUS_RESTRICT pcm, opus_val16 coef, opus_val16 *tf_estimate)
{
   enum { LEN2 = UPSAMPLE16*(N16+OVERLAP16)/2 };
   int i, shift;
   opus_val32 mem0=0, mem1=0, mean=0, norm;
   opus_int32 peak=1, unmask=0;
   opus_int32 maxE=0;
   opus_val16 tf_max;
   opus_int32 *e;
   VARDECL(opus_int32, energy);
   SAVE_STACK;
   ALLOC(energy, LEN2, opus_int32);

   /* The filter output stays below 18400 for any int16 input, so no saturation here. */
#define HP_STEP(x, t) do { opus_val32 y_ = mem0 + (x); mem0 = mem1 + y_ - SHL32(x,1); mem1 = (x) - SHR32(y_,1); \
      (t) = PSHR32(y_, 2); } while (0)
#ifdef __ARM_FEATURE_DSP
#define PAIR(t0, t1) do { int32_t p_ = (int32_t)(((uint32_t)(t1)<<16) | ((t0)&0xFFFF)), n_ = __ssub16(0, p_); \
      peak |= __sel(n_, p_); *e++ = __smuad(p_, p_); } while (0)
#else
#define PAIR(t0, t1) do { peak |= ABS32(t0) | ABS32(t1); *e++ = MULT16_16(t0,t0) + MULT16_16(t1,t1); } while (0)
#endif
   e = energy;
   for (i=0;i<N16+OVERLAP16;i+=2)
   {
      opus_int32 a = pcm[i], b = pcm[i+1];
      opus_int32 a1 = SHR32(-SHR32(MULT16_16(coef, a), 15-SIG_SHIFT), SIG_SHIFT);
      opus_int32 b1 = SHR32(-SHR32(MULT16_16(coef, b), 15-SIG_SHIFT), SIG_SHIFT);
      opus_int32 t0, t1, t2, t3, t4, t5;
      if (i==4)
         peak = 1; /* the first 12 filter outputs do not count */
      HP_STEP(a, t0);
      HP_STEP(a1, t1);
      HP_STEP(0, t2);
      HP_STEP(b, t3);
      HP_STEP(b1, t4);
      HP_STEP(0, t5);
      PAIR(t0, t1);
      PAIR(t2, t3);
      PAIR(t4, t5);
   }
   OPUS_CLEAR(energy, 6);
#undef HP_STEP
#undef PAIR
   peak = (peak | peak>>16) & 0x7FFF;

   /* Normalize, then forward masking: 6.7 dB/ms. Everything stays within 0..32767. */
   shift = 2*(14-celt_ilog2(peak));
   mem0 = 0;
   for (i=0;i<LEN2;i++)
   {
      opus_int32 x2 = PSHR32(SHL32(energy[i], shift), 16);
      mean += x2;
      mem0 += PSHR32(x2-mem0, 4);
      energy[i] = mem0;
   }
   /* Backward masking: 13.9 dB/ms */
   mem0 = 0;
   for (i=LEN2-1;i>=0;i--)
   {
      mem0 += PSHR32(energy[i]-mem0, 3);
      energy[i] = mem0;
      maxE = MAX32(maxE, mem0);
   }
   mean = MULT16_16(celt_sqrt(mean), celt_sqrt(MULT16_16(maxE, LEN2>>1)));
   norm = SHL32(EXTEND32(LEN2), 6+14)/ADD32(EPSILON, SHR32(mean, 1));
   for (i=12;i<LEN2-5;i+=4)
   {
      int id = MULT16_32_Q15(energy[i]+EPSILON, norm);
      unmask += inv_table[MAX32(0, MIN32(127, id))];
   }
   unmask = 64*unmask*4/(6*(LEN2-17));
   tf_max = MAX16(0, celt_sqrt(27*unmask)-42);
   *tf_estimate = celt_sqrt(MAX32(0, SHL32(MULT16_16(QCONST16(0.0069f,14), MIN16(163, tf_max)), 14)-QCONST32(0.139f,28)));
   RESTORE_STACK;
   return unmask>200;
}

static void compute_mdcts_16k(int shortBlocks, celt_sig * OPUS_RESTRICT in, celt_sig * OPUS_RESTRICT out, int arch)
{
   int b;
   if (shortBlocks)
   {
      for (b=0;b<shortBlocks;b++)
         clt_mdct_forward(&mdct80, in+b*OVERLAP16, &out[b], window40, OVERLAP16, 0, shortBlocks, arch);
   } else {
      clt_mdct_forward(&mdct640, in, out, window40, OVERLAP16, 0, 1, arch);
   }
   OPUS_CLEAR(&out[N16], (UPSAMPLE16-1)*N16);
}

/* Pre-emphasis and transient detection for one frame. in gets OVERLAP16+N16 samples. */
static void front_end_16k(const opus_val16 *pcm, celt_sig *in, opus_val16 coef, celt_16k_mem *mem,
      opus_val16 *tf_estimate, int *is_transient)
{
   VARDECL(opus_int16, buf);
   SAVE_STACK;
   ALLOC(buf, OVERLAP16+N16, opus_int16);
   OPUS_COPY(buf, mem->pcm, OVERLAP16);
   OPUS_COPY(buf+OVERLAP16, pcm, N16);
   OPUS_COPY(in, mem->in, OVERLAP16);
   preemphasis_16k(buf, in, mem);
   OPUS_COPY(mem->pcm, buf+N16, OVERLAP16);
   OPUS_COPY(mem->in, in+N16, OVERLAP16);
   *is_transient = transient_analysis_16k(buf, coef, tf_estimate);
   RESTORE_STACK;
}

#endif
