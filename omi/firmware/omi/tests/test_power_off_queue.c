#include <assert.h>
#include <setjmp.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#define ATOMIC_INIT(v) (v)
typedef int atomic_t;
#define ARG_UNUSED(x) (void) (x)
typedef struct {
    int ticks;
} k_timeout_t;
#define K_FOREVER ((k_timeout_t){-1})
#define SYS_FOREVER_MS (-1)
#define LOG_INF(...)
#define K_SEM_DEFINE(name, initial, limit) static int name = initial
#define K_THREAD_DEFINE(name, stack, fn, p1, p2, p3, priority, options, delay)                                         \
    static void (*name)(void *, void *, void *) = fn;                                                                  \
    static const bool name##_starts_suspended = (delay == SYS_FOREVER_MS)
static jmp_buf finished;
static unsigned gives, delays, shutdowns, critical_shutdowns;
static int atomic_get(int *v)
{
    return *v;
}
static void atomic_set(int *v, int newval)
{
    *v = newval;
}
static bool atomic_cas(int *v, int old, int newval)
{
    if (*v != old)
        return false;
    *v = newval;
    return true;
}
static void k_sem_give(int *s)
{
    *s = 1;
    gives++;
}
static void k_sem_take(int *s, k_timeout_t t)
{
    assert(t.ticks == -1);
    if (!*s)
        longjmp(finished, 1);
    *s = 0;
}
static void k_msleep(int n)
{
    assert(n == 50);
    delays++;
}
static void turnoff_all(void)
{
    shutdowns++;
}
static void turnoff_critical(void)
{
    critical_shutdowns++;
}
#include "power_off.inc"
int main(void)
{
    assert(power_off_thread_starts_suspended);
    assert(!power_control_off_pending());
    assert(power_control_schedule_off() == 0);
    assert(power_control_schedule_off() == 0 && gives == 1 && shutdowns == 0);
    assert(power_control_off_pending());
    if (setjmp(finished) == 0)
        power_off_thread(NULL, NULL, NULL);
    assert(delays == 1 && shutdowns == 1 && critical_shutdowns == 0);
    /* Critical battery shutdown bypasses the 50 ms ATT delay and calls turnoff_critical(). */
    atomic_set(&power_off_pending, 0);
    atomic_set(&power_off_critical, 1);
    assert(power_control_schedule_off() == 0);
    if (setjmp(finished) == 0)
        power_off_thread(NULL, NULL, NULL);
    assert(delays == 1 && shutdowns == 1 && critical_shutdowns == 1);
    puts("production shutdown worker queues once, defers, and calls orderly/critical shutdown passed");
}
