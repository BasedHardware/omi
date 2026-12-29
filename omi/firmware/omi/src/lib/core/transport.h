#ifndef TRANSPORT_H
#define TRANSPORT_H

#include <zephyr/drivers/sensor.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/atomic.h>
#ifdef CONFIG_OMI_ENABLE_BATTERY
extern uint8_t battery_percentage;
#endif
/**
 * @brief Initialize the BLE transport logic
 *
 * Initializes the BLE Logic
 *
 * @return 0 if successful, negative errno code if error
 */
int transport_start();
int transport_start_safe(void);
bool transport_advertising_started(void);

/**
 * @brief Turn off the BLE transport
 *
 * @return 0 if successful, negative errno code if error
 */
int transport_off();

/**
 * @brief Broadcast audio packets over BLE
 *
 * @param buffer Buffer containing audio data
 * @param size Size of the audio data
 * @param frame Capture-frame ordinal used to correlate the End checkpoint
 * @return 0 if successful, negative errno code if error
 */
int broadcast_audio_packets(uint8_t *buffer, size_t size, uint32_t frame);

/**
 * @brief Get the current BLE connection
 *
 * @return Pointer to current connection, or NULL if not connected
 */
struct bt_conn *get_current_connection();

struct bt_conn *get_current_connection_ref(void);
void transport_set_bulk_sync(struct bt_conn *conn, bool active);
void transport_expect_phone_writes(void);
bool transport_audio_streaming(struct bt_conn *conn);

/**
 * @brief Acquire / release a shared BLE TX-throttle slot.
 *
 * The audio pusher and the storage-sync path both take a slot before each bulk
 * notification, capping their COMBINED in-flight count at
 * (CONFIG_BT_CONN_TX_MAX - reserved) so a couple of TX buffers always stay free
 * for short control notifications (battery / charging / status). The slot is
 * released from the notification's bt_gatt_notify_cb completion callback.
 *
 * @return acquire: 0 on success, negative errno on timeout.
 */
int transport_bulk_tx_acquire(k_timeout_t timeout);
void transport_bulk_tx_release(void);
int transport_bulk_tx_acquire_gen(k_timeout_t timeout, uint32_t *out_gen);
void transport_bulk_tx_release_gen(uint32_t token_gen);

/**
 * @brief Queue orderly shutdown on the dedicated power_off_thread (never blocks
 *        the system workqueue).
 */
void transport_request_power_off(void);

/**
 * @brief Queue critical battery shutdown (skips haptic and cuts IMU rail) on
 *        the dedicated power_off_thread.
 */
void transport_request_critical_power_off(void);

/**
 * @brief Flush any partial packed storage record before cutting SD power for
 *        hardware AAD sleep.
 */
void transport_flush_storage_pack(void);

#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE
extern atomic_t omi_live_persist_records_queued;
extern atomic_t omi_live_persist_records_dropped;
extern atomic_t omi_live_persist_frames_dropped;
#endif

#endif // TRANSPORT_H
