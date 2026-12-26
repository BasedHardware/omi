#pragma once
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>

#ifndef ARG_UNUSED
#define ARG_UNUSED(x) ((void) (x))
#endif

#ifndef K_FOREVER
#define K_FOREVER 0
#endif

typedef int k_timeout_t;

struct k_mutex {
    int locked;
};

static inline int k_mutex_init(struct k_mutex *mutex)
{
    mutex->locked = 0;
    return 0;
}

static inline int k_mutex_lock(struct k_mutex *mutex, k_timeout_t timeout)
{
    ARG_UNUSED(timeout);
    mutex->locked = 1;
    return 0;
}

static inline int k_mutex_unlock(struct k_mutex *mutex)
{
    mutex->locked = 0;
    return 0;
}

struct k_work;
typedef void (*k_work_handler_t)(struct k_work *work);
struct k_work {
    k_work_handler_t handler;
};

static inline void k_work_init(struct k_work *work, k_work_handler_t handler)
{
    work->handler = handler;
}

#ifdef Z_SETTINGS_STUB_CUSTOM_WORK
int k_work_submit(struct k_work *work);
int64_t k_uptime_get(void);
#else
static inline int k_work_submit(struct k_work *work)
{
    if (work && work->handler) {
        work->handler(work);
    }
    return 1;
}

static inline int64_t k_uptime_get(void)
{
    return 0;
}
#endif
