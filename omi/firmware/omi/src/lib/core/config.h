#ifndef CONFIG_OMI_NATIVE_SIM
#include <haly/nrfy_gpio.h>
#endif

// #define SAMPLE_RATE 16000
#define MIC_GAIN 64
#define MIC_IRC_PRIORITY 7
#define AUDIO_BUFFER_SAMPLES 16000 // 1s
#define NETWORK_RING_BUF_SIZE 32   // number of frames * CODEC_OUTPUT_MAX_BYTES
#define MINIMAL_PACKET_SIZE 100    // Less than that doesn't make sence to send anything at all

// Legacy XIAO mic pin macros below are unused by CV1.
// CV1 uses boards/omi/omi-pinctrl.dtsi (DIN P1.00, CLK P1.01) and
// omi_nrf5340_cpuapp.dts (PDM_EN P1.04).
// PIN definitions
// https://github.com/Seeed-Studio/Adafruit_nRF52_Arduino/blob/5aa3573913449410fd60f76b75673c53855ff2ec/variants/Seeed_XIAO_nRF52840_Sense/variant.cpp#L34
#define PDM_DIN_PIN NRF_GPIO_PIN_MAP(0, 16)
#define PDM_CLK_PIN NRF_GPIO_PIN_MAP(1, 0)
#define PDM_PWR_PIN NRF_GPIO_PIN_MAP(1, 10)

// Codecs
#ifdef CONFIG_OMI_CODEC_OPUS
#define CODEC_OPUS 1
#else
#error "Enable CONFIG_OMI_CODEC_OPUS in the project .conf file"
#endif

#if CODEC_OPUS
#define CODEC_PACKAGE_SAMPLES 320
#define CODEC_OUTPUT_MAX_BYTES CODEC_PACKAGE_SAMPLES / 2
#define CODEC_OPUS_BITRATE CONFIG_OMI_CODEC_OPUS_BITRATE
#define CODEC_OPUS_VBR 1 // Or 1
#ifdef CONFIG_OMI_CODEC_OPUS_SILK
/* Never set VOIP without CONFIG_OPUS_MODE_SILK below. A CELT-only build then
 * emits 2-byte SILK-labelled packets that decode to silence: total audio loss. */
#define CODEC_OPUS_APPLICATION OPUS_APPLICATION_VOIP
#define CODEC_OPUS_COMPLEXITY 0
#else
#define CODEC_OPUS_APPLICATION OPUS_APPLICATION_RESTRICTED_LOWDELAY
#define CODEC_OPUS_COMPLEXITY 3
#endif
#endif
#ifdef CONFIG_OMI_CODEC_OPUS_SILK
#define CONFIG_OPUS_MODE CONFIG_OPUS_MODE_SILK
#else
#define CONFIG_OPUS_MODE CONFIG_OPUS_MODE_CELT
#endif

// Codec IDs

#ifdef CODEC_OPUS
#define CODEC_ID 21
#endif

// Logs
// #define LOG_DISCARDED
