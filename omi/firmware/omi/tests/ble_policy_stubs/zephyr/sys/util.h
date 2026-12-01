/* Host stub: the util macros src/bond_store.c uses. */
#ifndef BLE_POLICY_STUB_UTIL_H
#define BLE_POLICY_STUB_UTIL_H

#include <stddef.h>

#ifndef ARG_UNUSED
#define ARG_UNUSED(x) (void) (x)
#endif
#ifndef MIN
#define MIN(a, b) (((a) < (b)) ? (a) : (b))
#endif
#ifndef CONTAINER_OF
#define CONTAINER_OF(ptr, type, field) ((type *) (((char *) (ptr)) - offsetof(type, field)))
#endif

#endif
