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
 * @return 0 if successful, negative errno code if error
 */
int broadcast_audio_packets(uint8_t *buffer, size_t size);

/**
 * @brief Get the current BLE connection
 *
 * @return Pointer to current connection, or NULL if not connected
 */
struct bt_conn *get_current_connection();

struct bt_conn *get_current_connection_ref(void);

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
 * @brief Clear the stored BLE bond so a different phone can pair.
 *
 * Disconnects the current central, removes every bond with
 * bt_unpair(BT_ID_DEFAULT, NULL) and restarts advertising with the identity
 * address. With CONFIG_BT_MAX_PAIRED=1 and no key overwrite this is the only
 * way to move the pendant to a new phone. Blocks for up to about 1 s; do not
 * call it from the Bluetooth RX thread or the system workqueue.
 *
 * @return 0 on success, negative errno on failure
 */
int transport_clear_bonds(void);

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

#ifdef CONFIG_OMI_ENABLE_OFFLINE_STORAGE
extern atomic_t omi_live_persist_records_queued;
extern atomic_t omi_live_persist_records_dropped;
extern atomic_t omi_live_persist_frames_dropped;
#endif

#endif // TRANSPORT_H
