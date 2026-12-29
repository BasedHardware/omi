#include <assert.h>
#include <pthread.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/types.h>

#include "diagnostics.h"
int64_t test_uptime;
#ifndef CONFIG_BT_EATT
#define CONFIG_BT_EATT 0
#endif
#define CONFIG_BT_MAX_CONN 2
#define BUILD_ASSERT(c, m) _Static_assert(c, m)
#define IS_ENABLED(c) (c)
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define BT_GATT_ERR(e) (-(e))
#define BT_ATT_ERR_INVALID_OFFSET 7
#define BT_ATT_ERR_UNLIKELY 14
struct bt_conn {
    uint8_t index;
};
struct bt_gatt_attr {
    int unused;
};
#define BT_CONN_TYPE_LE 1
#define BT_CONN_STATE_CONNECTED 2
struct bt_conn_le_phy_info {
    uint8_t tx_phy, rx_phy;
};
struct bt_conn_info {
    uint8_t type, state;
    struct {
        uint16_t interval, latency, timeout;
        struct bt_conn_le_phy_info *phy;
    } le;
};
static struct bt_conn_le_phy_info phy = {2, 4};
static struct bt_conn_info link = {BT_CONN_TYPE_LE, BT_CONN_STATE_CONNECTED, {36, 7, 600, &phy}};
static int info_error;
static int bt_conn_get_info(struct bt_conn *conn, struct bt_conn_info *info)
{
    (void) conn;
    *info = link;
    return info_error;
}
static uint8_t bt_conn_index(struct bt_conn *c)
{
    return c->index;
}
struct k_spinlock {
    _Atomic unsigned busy;
};
typedef unsigned k_spinlock_key_t;
static k_spinlock_key_t k_spin_lock(struct k_spinlock *l)
{
    while (atomic_exchange_explicit(&l->busy, 1, memory_order_acquire))
        sched_yield();
    return 0;
}
static void k_spin_unlock(struct k_spinlock *l, k_spinlock_key_t key)
{
    (void) key;
    atomic_store_explicit(&l->busy, 0, memory_order_release);
}
/* Zephyr copy semantics shim, not the production ATT implementation. */
static ssize_t bt_gatt_attr_read(struct bt_conn *conn,
                                 const struct bt_gatt_attr *attr,
                                 void *buf,
                                 uint16_t len,
                                 uint16_t offset,
                                 const void *value,
                                 uint16_t size)
{
    (void) conn;
    (void) attr;
    if (offset > size)
        return BT_GATT_ERR(BT_ATT_ERR_INVALID_OFFSET);
    if (len > size - offset)
        len = size - offset;
    memcpy(buf, (const uint8_t *) value + offset, len);
    return len;
}
static void recovery_reset_read_cache(struct bt_conn *conn)
{
    (void) conn;
}
struct bt_conn_le_tx_power {
    uint8_t phy;
    int8_t current_level;
};
static int power_error;
static bool reset_in_flight;
static void diagnostics_reset_read_cache(struct bt_conn *conn);
static int bt_conn_le_get_tx_power_level(struct bt_conn *conn, struct bt_conn_le_tx_power *power)
{
    assert(power->phy == 0);
    if (reset_in_flight)
        diagnostics_reset_read_cache(conn);
    power->current_level = -4;
    return power_error;
}
#include "diagnostics_gatt_block.inc"
static uint32_t rd(const uint8_t *p)
{
    return (uint32_t) p[0] | (uint32_t) p[1] << 8 | (uint32_t) p[2] << 16 | (uint32_t) p[3] << 24;
}
static void *stress(void *arg)
{
    struct bt_conn *c = arg;
    uint8_t b[OMI_DIAGNOSTICS_SIZE];
    for (unsigned i = 0; i < 10000; i++) {
        assert(diagnostics_read_handler(c, 0, b, 22, 0) == 22);
        omi_diagnostics_inc_storage_error();
        assert(diagnostics_read_handler(c, 0, b + 22, 3, 22) == 3);
        if (i % 7 == 0)
            diagnostics_reset_read_cache(c);
    }
    return 0;
}
static void *reset_stress(void *arg)
{
    for (unsigned i = 0; i < 10000; i++)
        diagnostics_reset_read_cache(arg);
    return 0;
}
int main(void)
{
    struct bt_conn a = {0}, b = {1}, invalid = {2};
    uint8_t av[OMI_DIAGNOSTICS_SIZE], bv[OMI_DIAGNOSTICS_SIZE], v[OMI_DIAGNOSTICS_SIZE];
    assert(diagnostics_read_handler(&a, 0, av, 22, 0) == 22);
    sample_tx_power(&a);
    assert(diagnostics_read_handler(&a, 0, av, 1, 44) == 1 && av[0] == 0x80);
    assert(diagnostics_read_handler(&a, 0, av, 45, 0) == 45 && av[44] == 0xfc);
    reset_in_flight = true;
    sample_tx_power(&a);
    assert(diagnostics_read_handler(&a, 0, av, 45, 0) == 45 && av[44] == 0x80);
    reset_in_flight = false;
    sample_tx_power(&a);
    power_error = -1;
    sample_tx_power(&a);
    assert(diagnostics_read_handler(&a, 0, av, 45, 0) == 45 && av[44] == 0x80);
    for (unsigned i = 0; i < 255; i++)
        omi_diagnostics_inc_storage_error();
    omi_diagnostics_set_temperatures(-10, -4);
    assert(diagnostics_read_handler(&a, 0, av, 22, 0) == 22);
    omi_diagnostics_set_temperatures(650, 45);
    omi_diagnostics_inc_storage_error();
    assert(diagnostics_read_handler(&b, 0, bv, 22, 0) == 22);
    omi_diagnostics_inc_storage_error();
    assert(diagnostics_read_handler(&a, 0, av + 22, 3, 22) == 3);
    assert(diagnostics_read_handler(&b, 0, bv + 22, 3, 22) == 3);
    assert(rd(av + 21) == 255 && rd(bv + 21) == 256);
    assert(diagnostics_read_handler(&a, 0, av + 22, 22, 22) == 22);
    assert(rd(av + 38) == 0xfff6fff6U && av[42] == 0xfc && av[43] == 0xfc);
    assert(diagnostics_read_handler(&b, 0, bv + 22, 22, 22) == 22);
    assert(rd(bv + 38) == 0x028a028aU && bv[42] == 45 && bv[43] == 45);
    /* Invalid offsets cannot invalidate the pinned snapshot. */
    assert(diagnostics_read_handler(&a, 0, v, OMI_DIAGNOSTICS_SIZE, OMI_DIAGNOSTICS_SIZE + 1) == -7);
    assert(diagnostics_read_handler(&a, 0, av + 21, 4, 21) == 4 && rd(av + 21) == 255);
    assert(diagnostics_read_handler(&a, 0, v, OMI_DIAGNOSTICS_SIZE, OMI_DIAGNOSTICS_SIZE) == 0);
    assert(diagnostics_read_handler(&a, 0, v, OMI_DIAGNOSTICS_SIZE, 0) == OMI_DIAGNOSTICS_SIZE && rd(v + 21) == 257);
    assert(v[30] == 36 && v[32] == 7 && v[34] == 0x58 && v[35] == 2 && v[36] == 2 && v[37] == 4);
    /* Split read pins the link too, even when params/PHY change mid-read. */
    link.le.interval = 48;
    link.le.timeout = 500;
    phy.tx_phy = 1;
    assert(diagnostics_read_handler(&a, 0, v + 30, 8, 30) == 8 && v[30] == 36 && v[36] == 2);
    assert(diagnostics_read_handler(&a, 0, v, sizeof(v), 0) == sizeof(v));
    assert(v[30] == 48 && v[34] == 0xf4 && v[35] == 1 && v[36] == 1);
    link.le.phy = NULL;
    assert(diagnostics_read_handler(&a, 0, v, sizeof(v), 0) == sizeof(v));
    assert(v[30] == 48 && v[36] == 0xff && v[37] == 0xff);
    info_error = -1;
    assert(diagnostics_read_handler(&a, 0, v, sizeof(v), 0) == sizeof(v));
    for (unsigned i = 30; i < 38; i++)
        assert(v[i] == 0xff);
    info_error = 0;
    /* Simulate disconnect then same-index reconnect; no pointer is retained. */
    diagnostics_reset_read_cache(&a);
    struct bt_conn replacement = {0};
    omi_diagnostics_inc_storage_error();
    assert(diagnostics_read_handler(&replacement, 0, v + 21, 4, 21) == 4 && rd(v + 21) == 258);
    omi_diagnostics_inc_storage_error();
    assert(diagnostics_read_handler(&replacement, 0, v + 21, 4, 21) == 4 && rd(v + 21) == 258);
    assert(diagnostics_read_handler(&replacement, 0, v, OMI_DIAGNOSTICS_SIZE, 0) == OMI_DIAGNOSTICS_SIZE &&
           rd(v + 21) == 259);
    assert(diagnostics_read_handler(0, 0, v, OMI_DIAGNOSTICS_SIZE, 0) == -14);
    assert(diagnostics_read_handler(&invalid, 0, v, OMI_DIAGNOSTICS_SIZE, 0) == -14);
    diagnostics_reset_read_cache(0);
    diagnostics_reset_read_cache(&invalid);
    pthread_t t1, t2, t3;
    assert(!pthread_create(&t1, 0, stress, &a));
    assert(!pthread_create(&t2, 0, stress, &b));
    assert(!pthread_create(&t3, 0, reset_stress, &a));
    assert(!pthread_join(t1, 0));
    assert(!pthread_join(t2, 0));
    assert(!pthread_join(t3, 0));
    puts("PASS coherence, refresh, interleaved clients, direct offsets, invalid offsets, lifecycle slot reuse, "
         "concurrent cache read/reset stress");
    return 0;
}
