#pragma once
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#define CONFIG_LOG_DEFAULT_LEVEL 0
#define LOG_MODULE_REGISTER(...)
#define LOG_INF(...)
#define LOG_WRN(...)
#define LOG_ERR(...)
#define LOG_PRINTK(...)
#define BIT(n) (1U << (n))
#define MIN(a, b) ((a) < (b) ? (a) : (b))
#define K_FOREVER 0
#define K_MSEC(n) (n)
#define K_MUTEX_DEFINE(n) int n
struct k_spinlock {
    int held;
};
typedef int k_spinlock_key_t;
static inline int k_spin_lock(struct k_spinlock *l)
{
    assert(!l->held);
    l->held = 1;
    return 0;
}
static inline void k_spin_unlock(struct k_spinlock *l, int key)
{
    (void) key;
    assert(l->held);
    l->held = 0;
}
static inline void k_mutex_lock(int *m, int timeout)
{
    (void) timeout;
    assert(!*m);
    *m = 1;
}
static inline void k_mutex_unlock(int *m)
{
    assert(*m);
    *m = 0;
}
extern int64_t test_now;
static inline int64_t k_uptime_get(void)
{
    return test_now;
}
static inline void k_msleep(int n)
{
    test_now += n;
}
static inline void k_busy_wait(int n)
{
    (void) n;
}
struct device {
    const char *name;
};
static const struct device fake_device = {"host"};
#define DEVICE_DT_GET(n) (&fake_device)
#define DT_NODELABEL(n) n
// clang-format off: local and CI versions disagree on a brace in a macro body.
#define bat_chg_pin 7
#define vin_detect_pin 6
#define bat_read_pin 8
#define GPIO_DT_SPEC_GET(n,p) {.port = &fake_device, .pin = n}
#define GPIO_DT_SPEC_GET_OR(n,p,...) GPIO_DT_SPEC_GET(n,p)
// clang-format on
struct gpio_dt_spec {
    const struct device *port;
    int pin;
};
struct gpio_callback {
    int unused;
};
#define GPIO_INPUT 1
#define GPIO_OUTPUT 2
#define GPIO_PULL_UP 4
#define GPIO_INT_EDGE_BOTH 8
#define GPIO_INT_DISABLE 0
#define NRF_GPIO_DRIVE_S0H1 0
extern int test_charge_pin;
static inline int device_is_ready(const struct device *d)
{
    (void) d;
    return 1;
}
static inline int gpio_pin_configure_dt(const struct gpio_dt_spec *s, int f)
{
    (void) s;
    (void) f;
    return 0;
}
extern int test_vin;
static inline int gpio_pin_get_dt(const struct gpio_dt_spec *s)
{
    return s->pin == 6 ? test_vin : test_charge_pin;
}
static inline int gpio_pin_interrupt_configure_dt(const struct gpio_dt_spec *s, int f)
{
    (void) s;
    (void) f;
    return 0;
}
static inline void gpio_init_callback(struct gpio_callback *c,
                                      void (*cb)(const struct device *, struct gpio_callback *, uint32_t),
                                      uint32_t pins)
{
    (void) c;
    (void) cb;
    (void) pins;
}
static inline int gpio_add_callback(const struct device *d, struct gpio_callback *c)
{
    (void) d;
    (void) c;
    return 0;
}
