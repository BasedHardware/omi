// Firmware-equivalent Opus encoder (Omi_CV1_v3.0.21 config.h:25-31; codec.c:96-106 ctl list).
// stdin: s16le mono 16 kHz PCM. stdout: <u32le len><frame> per 20 ms frame.
#include <opus/opus.h>
#include <stdio.h>
#include <stdint.h>
int main(void) {
  int err; OpusEncoder *e = opus_encoder_create(16000, 1, OPUS_APPLICATION_RESTRICTED_LOWDELAY, &err);
  if (err) return 1;
  opus_encoder_ctl(e, OPUS_SET_BITRATE(32000));
  opus_encoder_ctl(e, OPUS_SET_VBR(1));
  opus_encoder_ctl(e, OPUS_SET_VBR_CONSTRAINT(0));
  opus_encoder_ctl(e, OPUS_SET_COMPLEXITY(3));
  opus_encoder_ctl(e, OPUS_SET_SIGNAL(OPUS_SIGNAL_VOICE));
  opus_encoder_ctl(e, OPUS_SET_LSB_DEPTH(16));
  opus_encoder_ctl(e, OPUS_SET_DTX(0));
  opus_encoder_ctl(e, OPUS_SET_INBAND_FEC(0));
  opus_encoder_ctl(e, OPUS_SET_PACKET_LOSS_PERC(0));
  int16_t pcm[320]; unsigned char out[160];
  while (fread(pcm, 2, 320, stdin) == 320) {
    int n = opus_encode(e, pcm, 320, out, 160);
    if (n <= 0) return 2;
    uint32_t l = n; fwrite(&l, 4, 1, stdout); fwrite(out, 1, n, stdout);
  }
  return 0;
}
