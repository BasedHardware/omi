#ifndef BOND_STORE_H
#define BOND_STORE_H

/* Error-reporting reads of the settings records behind Bluetooth bonds.
 *
 * The settings loader drops backend errors, and its NVS backend skips (and
 * deletes) a record it cannot read, so a failed read looks like an absent
 * bond. These helpers walk the NVS name and value entries directly and report
 * an unreadable record as an error, so "absent" is only ever a proven absence.
 * They never write. Without an NVS settings backend (SAFE on RAM settings)
 * they return -ENODEV.
 */

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>

/* "bt/keys/" + 12 hex digits + address type, as the host encodes it. */
#define BOND_STORE_KEY_NAME_LEN (sizeof("bt/keys/") - 1 + 13)

/* Called for every readable record; value_len is the stored value length.
 * Return nonzero to stop the walk (the walk then returns that value). */
typedef int (*bond_store_visit_t)(const char *name, size_t value_len, void *arg);

/* 0 after visiting every record, the visitor's nonzero value, or a negative
 * errno when a record or the record count could not be read. */
int bond_store_walk(bond_store_visit_t visit, void *arg);

/* Records whose name starts with prefix: count >= 0, or a negative errno. */
int bond_store_count(const char *prefix);

/* Stored value of the record named name: its length (copying at most len
 * bytes), -ENOENT when the record is absent, or another negative errno. */
ssize_t bond_store_read(const char *name, void *buf, size_t len);

/* The bond record name for a peer identity address: "bt/keys/<addr><type>". */
void bond_store_key_name(const uint8_t addr[6], uint8_t type, char *out, size_t out_len);

#endif
