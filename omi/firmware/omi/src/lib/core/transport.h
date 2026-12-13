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
bool transport_audio_streaming(struct bt_conn *conn);

/**
 * @brief Whether @p conn may carry user data.
 *
 * With CONFIG_OMI_REQUIRE_BLE_ENCRYPTION the link must be encrypted
 * (BT_SECURITY_L2). Check this before every notification: a bonded phone keeps
 * its CCC subscriptions across reconnects, so a subscription alone does not
 * prove the current link is encrypted, and a notification sent through a
 * characteristic declaration skips the host's own permission check.
 *
 * @return true when @p conn is non-NULL and secure enough
 */
bool transport_link_secure(struct bt_conn *conn);

/**
 * @brief Clear the stored BLE bond and open the pairing window.
 *
 * The on-device pairing gesture calls this. It retires the current link,
 * removes every bond from the host and from flash (verified by reading the
 * stored keys back), then opens a PAIRING_WINDOW_NORMAL_MS window in which
 * one phone may pair. With CONFIG_BT_MAX_PAIRED=1, no key overwrite and the
 * pairing-accept policy this is the only way to move the pendant to a new
 * phone. It returns an error, and opens no window, when the link does not
 * retire or the deletion cannot be proven. Blocks for up to about 2 s; do not
 * call it from the Bluetooth RX thread or the system workqueue.
 *
 * @return 0 on success, negative errno on failure
 */
int transport_clear_bonds(void);

/**
 * @brief Whether a physically opened pairing window currently admits a phone.
 */
bool transport_pairing_window_open(void);

/**
 * @brief First setup: with no bond stored, a button tap opens the pairing window.
 *
 * Covers a new pendant and the first boot after the upgrade migration cleared
 * old bonds. Does nothing while a bond exists (moving to a new phone needs the
 * reset gesture) or before the migration has completed durably.
 *
 * @return true when the tap opened the window
 */
bool transport_tap_opens_pairing(void);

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
