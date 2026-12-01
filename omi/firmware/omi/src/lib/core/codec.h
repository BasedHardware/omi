#ifndef CODEC_H
#define CODEC_H
#include <zephyr/kernel.h>

// Callback
typedef void (*codec_callback)(uint8_t *data, size_t len, uint32_t frame);
void set_codec_callback(codec_callback callback);

// Integration

int codec_receive_pcm(int16_t *data, uint32_t frame);

/**
 * @brief Initialize the Codec
 *
 * Initializes the codec
 *
 * @return 0 if successful, negative errno code if error
 */
int codec_start();

#endif