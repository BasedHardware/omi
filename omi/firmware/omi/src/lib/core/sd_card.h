#ifndef SD_CARD_H
#define SD_CARD_H

#include <stdbool.h>
#include <stdint.h>
#include <sys/types.h>
#include <zephyr/kernel.h>

#define MAX_STORAGE_BYTES 0x1E000000U
#define MAX_WRITE_SIZE 440U
#define RAW_AUDIO_TIMESTAMP_BYTES 4U
#define RAW_AUDIO_PACKET_BYTES (RAW_AUDIO_TIMESTAMP_BYTES + MAX_WRITE_SIZE)
#define MAX_FILENAME_LEN 64
#define MAX_AUDIO_FILES 100

typedef struct {
    uint64_t read_seq;
    uint64_t write_seq;
    uint64_t dropped_packets;
    uint64_t ring_id;
    uint32_t capacity_packets;
} sd_ring_info_t;

int app_sd_init(void);
int app_sd_off(void);
void app_sd_power_off_electrical(void);

/**
 * @brief Stop all SD mount attempts for the rest of this boot.
 *
 * Waits (bounded) for an in-flight attempt to finish. Shutdown calls it even
 * when the card is already off: a failing card sits powered off between
 * backoff retries, and a retry must not power it during System OFF entry.
 * app_sd_off() calls it too.
 */
void sd_begin_shutdown(void);
void sd_write_pause(bool pause);
bool is_sd_on(void);
/** @brief True when the SD is powered AND mounted (ring reads/writes will work). */
bool sd_is_ready(void);

/**
 * @brief Request the SD worker to power the SD NAND on (remount) or off.
 *
 * Async (posts to the priority queue). On power-on, SD is marked available
 * immediately so audio keeps being queued and buffers in the write queue until
 * the remount completes. Used to cut SD power while the mic is in AAD sleep.
 */
void sd_request_power(bool on);
void sd_notify_mic_sleep(bool sleeping);

#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE

uint32_t write_to_file(uint8_t *data, uint32_t length);

/** @brief Ring state after writing any buffered records to the card. */
int sd_ring_get_info(sd_ring_info_t *info);
/**
 * @brief Ring state for status reporting, without writing the card.
 *
 * write_seq includes records still buffered in RAM. Use sd_ring_get_info()
 * before reading or reclaiming, which need the committed state.
 */
int sd_ring_peek_info(sd_ring_info_t *info);
int sd_ring_read(uint64_t start_seq, uint8_t *buf, uint32_t max_bytes, uint32_t *bytes_read, uint32_t *packets_read);
int sd_ring_advance(uint64_t new_read_seq);
int sd_ring_advance_id(uint64_t ring_id, uint64_t new_read_seq);
int sd_ring_clear(void);

uint32_t sd_ring_write_record(const uint8_t *data, uint32_t length, uint32_t live_session, uint16_t live_index);

uint32_t get_file_size(void);
int get_current_filename(char *buf, size_t buf_size);
int clear_audio_directory(void);
int save_offset(const char *filename, uint32_t offset);
int get_offset(char *filename, uint32_t *offset);
int create_new_audio_file(void);
void sd_notify_ble_state(bool connected);
int get_audio_file_stats(uint32_t *file_count, uint64_t *total_size);
int get_audio_file_list(char filenames[][MAX_FILENAME_LEN], int max_files, int *count);
int get_audio_file_list_with_sizes(char filenames[][MAX_FILENAME_LEN], uint32_t *sizes, int max_files, int *count);
int delete_audio_file(const char *filename);
int sd_flush_current_file(void);
void sd_notify_time_synced(uint32_t utc_time);
int read_audio_data(const char *filename, uint8_t *buf, int amount, int offset);

#endif

#endif