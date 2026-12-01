#ifndef BOND_STORE_H
#define BOND_STORE_H

/* Error-reporting access to the NVS settings records behind Bluetooth bonds.
 *
 * Zephyr's NVS settings loader reads a record it cannot read as a half-written
 * one: it deletes both of its entries and lowers the stored record count, for
 * every record it meets, whatever subtree is being loaded. These helpers read
 * the NVS name and value entries directly, report an unreadable record as an
 * error (so "absent" is only ever a proven absence), and never write.
 *
 * Boot loads go through bond_store_load_subtree(): it reads every record of
 * the subtree once, before calling any handler, applies only those bytes,
 * never runs the stock NVS loader and never prunes. Without an NVS settings backend (SAFE on the RAM store) the
 * readers return -ENODEV and the loaders use the stock loader, which has
 * nothing to prune there.
 */

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>
#include <zephyr/settings/settings.h>

/* "bt/keys/" + 12 hex digits + address type, as the host encodes it. */
#define BOND_STORE_KEY_NAME_LEN (sizeof("bt/keys/") - 1 + 13)

/* Called for every readable record whose name starts with the walk's prefix;
 * value_len is the stored value length. Return nonzero to stop the walk (the
 * walk then returns that value). */
typedef int (*bond_store_visit_t)(const char *name, size_t value_len, void *arg);

/* Visits every record whose name starts with prefix, reading its full value
 * first. Returns 0, the visitor's nonzero value, or a negative errno when the
 * record count, any record name, or a matching record's value could not be
 * read: an unreadable name could belong to any prefix. */
int bond_store_walk(const char *prefix, bond_store_visit_t visit, void *arg);

/* bond_store_walk() without reading values (value_len is 0): lists records,
 * including one whose value no longer reads, so they can be deleted by name. */
int bond_store_names(const char *prefix, bond_store_visit_t visit, void *arg);

/* Records whose name starts with prefix: count >= 0, or a negative errno. */
int bond_store_count(const char *prefix);

/* Stored value of the record named name: its length (copying at most len
 * bytes), -ENOENT when the record is absent, or another negative errno. */
ssize_t bond_store_read(const char *name, void *buf, size_t len);

/* The bond record name for a peer identity address: "bt/keys/<addr><type>". */
void bond_store_key_name(const uint8_t addr[6], uint8_t type, char *out, size_t out_len);

#if defined(CONFIG_BT_SETTINGS) || defined(CONFIG_OMI_SIM_BOND_STORE_READ_FAULT) || defined(BOND_STORE_HOST_TEST)
/* settings_load_subtree() and settings_load_subtree_direct() without writes,
 * under the settings lock. The NVS record count must read back as the
 * backend's own count, and every record in the subtree (name and full value)
 * is read once into a staged copy before any handler runs; a record that does
 * not read fails the load and nothing is applied. Handlers then get only the
 * staged bytes, never a second read. A record whose name reads outside the
 * subtree is skipped, never touched. A direct callback's negative result is
 * returned. Commit handlers then run as in the stock load, so their saves
 * (identity, database hash) still reach flash. When the count cannot be
 * trusted, writes are refused for the rest of the boot: a save would reuse a
 * record's id. */
int bond_store_load_subtree(const char *subtree);
int bond_store_load_subtree_direct(const char *subtree, settings_load_direct_cb cb, void *param);

/* Bond, identity and IRK records whose handler rejected them in the last load:
 * the host runs without them, so SAFE keeps its settings guard armed. */
int bond_store_rejected(void);
#else
#define bond_store_load_subtree(subtree) settings_load_subtree(subtree)
#define bond_store_load_subtree_direct(subtree, cb, param) settings_load_subtree_direct(subtree, cb, param)
#define bond_store_rejected() 0
#endif

#endif
