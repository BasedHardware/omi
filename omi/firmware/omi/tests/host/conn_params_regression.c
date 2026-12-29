#ifdef OMI_CV1_BLE_BASELINE
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

#define LOG_INF(...) ignore_log(__VA_ARGS__)
#define LOG_WRN(...) ignore_log(__VA_ARGS__)
static void ignore_log(const char *format, ...)
{
    (void) format;
}

struct bt_conn {
    uint8_t index;
};
struct bt_le_conn_param {
    uint16_t interval_min, interval_max, latency, timeout;
};
static unsigned calls;
static uint16_t requested_timeout;
static int api_error;
static unsigned sleeps;
static void k_sleep(unsigned millis)
{
    assert(millis == 300);
    sleeps++;
}
#define K_MSEC(ms) (ms)
#define EXPECTED_TIMEOUT 400
static int bt_conn_le_param_update(struct bt_conn *conn, const struct bt_le_conn_param *p)
{
    (void) conn;
    assert(p->interval_min == 6 && p->interval_max == 12 && p->latency == 0 && p->timeout == EXPECTED_TIMEOUT);
    /* Convert both sides to microseconds; mixed Bluetooth units must not be compared directly. */
    assert(p->interval_max * 1250U * (p->latency + 1U) * 3U < p->timeout * 10000U);
    requested_timeout = p->timeout;
    calls++;
    return api_error;
}
#include "conn_params_baseline_block.inc"
int main(void)
{
    struct bt_conn a = {0};
    update_conn_params(&a); /* Initial request counts toward the same budget. */
    _le_param_updated(&a, 24, 0, 600);
    assert(calls == 1);
    for (unsigned i = 0; i < 8; i++)
        _le_param_updated(&a, 25, 0, 400);
    printf("initial plus eight callbacks: %u requests, timeout %u ms\n", calls, requested_timeout * 10U);
    assert(calls == 9 && sleeps == 0);
    api_error = -16;
    _le_param_updated(&a, 25, 0, 400);
    assert(calls == 12 && sleeps == 2);
    printf("immediate API failure: %u sleeps\n", sleeps);
    return 0;
}
#else
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>

#define CONFIG_BT_CONN_PARAM_UPDATE_TIMEOUT 5000
#define BT_CONN_STATE_CONNECTED 1
#define K_NO_WAIT 0
#define K_MSEC(ms) (ms)
#define ARG_UNUSED(arg) (void) (arg)
#define LOG_INF(...) ignore_log(__VA_ARGS__)
#define LOG_WRN(...) ignore_log(__VA_ARGS__)

struct bt_le_conn_param {
    uint16_t interval_min, interval_max, latency, timeout;
};
struct bt_conn_info {
    int state;
    struct {
        uint16_t interval, latency, timeout;
    } le;
};
struct bt_conn {
    struct bt_conn_info info;
    unsigned refs;
};
struct k_work {
    void (*handler)(struct k_work *);
    int64_t due;
};
#define K_WORK_DELAYABLE_DEFINE(name, fn) struct k_work name = {fn, -1}

typedef int k_spinlock_key_t;
static int connection_lock;
static struct bt_conn *current_connection;
static int64_t now;
static int api_error;
static unsigned fast_calls;
static unsigned steady_calls;
static unsigned responsive_calls;

static void ignore_log(const char *format, ...)
{
    (void) format;
}
static k_spinlock_key_t k_spin_lock(int *lock)
{
    assert(*lock == 0);
    *lock = 1;
    return 0;
}
static void k_spin_unlock(int *lock, k_spinlock_key_t key)
{
    assert(*lock == 1 && key == 0);
    *lock = 0;
}
static int64_t k_uptime_get(void)
{
    return now;
}
static void k_work_reschedule(struct k_work *work, int64_t delay)
{
    work->due = now + delay;
}
static void k_work_schedule(struct k_work *work, int64_t delay)
{
    if (work->due < 0) {
        k_work_reschedule(work, delay);
    }
}
static void k_work_cancel_delayable(struct k_work *work)
{
    work->due = -1;
}
static struct bt_conn *get_current_connection_ref(void)
{
    if (current_connection != NULL) {
        current_connection->refs++;
    }
    return current_connection;
}
static void bt_conn_unref(struct bt_conn *conn)
{
    assert(conn->refs != 0);
    conn->refs--;
}
static int bt_conn_get_info(struct bt_conn *conn, struct bt_conn_info *info)
{
    assert(conn->refs != 0);
    *info = conn->info;
    return 0;
}
static int bt_conn_le_param_update(struct bt_conn *conn, const struct bt_le_conn_param *param)
{
    assert(connection_lock == 0 && conn->refs != 0);
    assert(param->timeout == 600);
    assert(param->interval_max * 1250U * (param->latency + 1U) * 3U < param->timeout * 10000U);
    /* Apple: interval max * (latency + 1) at most 2 s. */
    assert(param->interval_max * 1250U * (param->latency + 1U) <= 2000000U);
    if (param->interval_min == 12) {
        assert(param->interval_max == 12 && param->latency == 0);
        fast_calls++;
    } else {
        assert(param->interval_min == 36 && param->interval_max == 48);
        if (param->latency == 0) {
            responsive_calls++;
        } else {
            assert(param->latency == 4);
            steady_calls++;
        }
    }
    return api_error;
}

/* Compile the production policy with no sleeping or audio I/O shims. */
#include "conn_params_block.inc"

static void run_until(int64_t until)
{
    while (conn_param_work.due >= 0 && conn_param_work.due <= until) {
        now = conn_param_work.due;
        conn_param_work.due = -1;
        conn_param_work.handler(&conn_param_work);
    }
    now = until;
}

/* A link the central accepted: bulk sync skips no events, the steady profile does. */
static void set_interval(struct bt_conn *conn, uint16_t interval)
{
    conn->info.le.interval = interval;
    conn->info.le.latency = interval == 12 ? 0 : 4;
}

int main(void)
{
    struct bt_conn a = {.info = {BT_CONN_STATE_CONNECTED, {24, 0, 400}}};
    struct bt_conn b = {.info = {BT_CONN_STATE_CONNECTED, {40, 4, 600}}};

    current_connection = &a;
    conn_params_start();
    transport_set_bulk_sync(&a, true);
    run_until(100);
    transport_set_bulk_sync(&a, false);
    run_until(5000);
    assert(fast_calls == 0 && steady_calls == 1);

    set_interval(&a, 48);
    a.info.le.timeout = 600;
    conn_params_changed(&a);
    run_until(7000);
    assert(steady_calls == 1);

    /* A late central acceptance after the drain ends still triggers a return. */
    transport_set_bulk_sync(&a, true);
    run_until(7000);
    assert(fast_calls == 1 && steady_calls == 1);
    transport_set_bulk_sync(&a, false);
    run_until(7000);
    set_interval(&a, 12);
    conn_params_changed(&a);
    run_until(7000);
    assert(fast_calls == 1 && steady_calls == 2);

    /* A busy or silent central cannot trigger unbounded retries. Each new
     * profile gets an initial proposal without replenishing the retry budget. */
    set_interval(&a, 48);
    transport_set_bulk_sync(&a, true);
    api_error = -EBUSY;
    run_until(20000);
    assert(fast_calls == 5 && steady_calls == 2);
    for (unsigned i = 0; i < 1000; i++) {
        conn_params_changed(&a);
        run_until(20000);
    }
    assert(fast_calls == 5);
    set_interval(&a, 12);
    conn_params_changed(&a);
    run_until(20000);
    set_interval(&a, 48);
    conn_params_changed(&a);
    run_until(20000);
    assert(fast_calls == 5); /* A transient accepted interval does not refill retries. */
    transport_set_bulk_sync(&a, false);
    run_until(20000);
    transport_set_bulk_sync(&a, true);
    run_until(25000);
    assert(fast_calls == 6);
    transport_set_bulk_sync(&a, false);
    set_interval(&a, 12);
    run_until(40000);
    assert(steady_calls == 3);

    current_connection = NULL;
    conn_params_stop();
    current_connection = &b;
    conn_params_start();
    transport_set_bulk_sync(&a, true);
    conn_params_changed(&a);
    run_until(45000);
    assert(fast_calls == 6 && steady_calls == 3);
    transport_set_bulk_sync(&b, true);
    run_until(45000);
    assert(fast_calls == 7);
    run_until(51000);
    assert(fast_calls == 10); /* A new link gets its own budget, even on API failure. */
    current_connection = NULL;
    conn_params_stop();
    run_until(55000);
    assert(fast_calls == 10 && steady_calls == 3 && a.refs == 0 && b.refs == 0);

    /* A firmware upload turns skipped events off, and quiet turns them back on. */
    transport_expect_phone_writes(); /* no link: ignored */
    struct bt_conn c = {.info = {BT_CONN_STATE_CONNECTED, {48, 4, 600}}};
    api_error = 0;
    current_connection = &c;
    conn_params_start();
    run_until(61000);
    assert(steady_calls == 3 && responsive_calls == 0);
    for (int64_t t = 61000; t < 91000; t += 100) {
        transport_expect_phone_writes();
        run_until(t + 100);
        if (responsive_calls == 1 && c.info.le.latency != 0) {
            c.info.le.latency = 0;
            conn_params_changed(&c);
        }
    }
    assert(responsive_calls == 1 && steady_calls == 3);
    run_until(100000);
    assert(steady_calls == 3);
    run_until(101000);
    assert(steady_calls == 4 && responsive_calls == 1);
    c.info.le.latency = 4;
    conn_params_changed(&c);
    run_until(130000);
    assert(steady_calls == 4 && responsive_calls == 1 && c.refs == 0);

    puts("PASS steady, bulk and upload profiles, late acceptance, refusal limits, and disconnect reset");
    return 0;
}
#endif
