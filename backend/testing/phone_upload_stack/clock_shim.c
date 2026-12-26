/* Moves wall-clock time for every process of the phone upload stack.
 *
 * OMI_CLOCK_OFFSET_FILE names an 8-byte file holding a signed nanosecond offset.
 * Each process maps it, so one write moves the phone, the API and Redis together.
 * Monotonic clocks are left alone: timeouts and event loops keep real time.
 */
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdint.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>

static volatile int64_t *offset_ns;

__attribute__((constructor)) static void map_offset(void) {
    const char *path = getenv("OMI_CLOCK_OFFSET_FILE");
    int fd = path ? open(path, O_RDONLY) : -1;
    if (fd < 0) return;
    void *page = mmap(NULL, sizeof(int64_t), PROT_READ, MAP_SHARED, fd, 0);
    close(fd);
    if (page != MAP_FAILED) offset_ns = page;
}

static int64_t offset(void) { return offset_ns ? *offset_ns : 0; }

static int shift(int result, struct timespec *t) {
    if (result != 0 || !t) return result;
    int64_t ns = (int64_t)t->tv_sec * 1000000000LL + t->tv_nsec + offset();
    t->tv_sec = ns / 1000000000LL;
    t->tv_nsec = ns % 1000000000LL;
    return 0;
}

static int shift_tv(int result, struct timeval *t) {
    if (result != 0 || !t) return result;
    int64_t us = (int64_t)t->tv_sec * 1000000LL + t->tv_usec + offset() / 1000;
    t->tv_sec = us / 1000000LL;
    t->tv_usec = us % 1000000LL;
    return 0;
}

#ifdef __APPLE__
#define REPLACE(fn, original)                                       \
    __attribute__((used)) static const struct {                     \
        const void *a, *b;                                          \
    } fn##_entry __attribute__((section("__DATA,__interpose"))) = { \
        (const void *)fn, (const void *)original}

static int phone_clock_gettime(clockid_t id, struct timespec *t) {
    int result = clock_gettime(id, t);
    return id == CLOCK_REALTIME ? shift(result, t) : result;
}
static int phone_gettimeofday(struct timeval *t, void *zone) { return shift_tv(gettimeofday(t, zone), t); }
static time_t phone_time(time_t *out) {
    struct timespec t;
    phone_clock_gettime(CLOCK_REALTIME, &t);
    if (out) *out = t.tv_sec;
    return t.tv_sec;
}
REPLACE(phone_clock_gettime, clock_gettime);
REPLACE(phone_gettimeofday, gettimeofday);
REPLACE(phone_time, time);
#else
#include <dlfcn.h>
int clock_gettime(clockid_t id, struct timespec *t) {
    static int (*real)(clockid_t, struct timespec *);
    if (!real) real = dlsym(RTLD_NEXT, "clock_gettime");
    int result = real(id, t);
    return id == CLOCK_REALTIME || id == CLOCK_REALTIME_COARSE ? shift(result, t) : result;
}
int gettimeofday(struct timeval *restrict t, void *restrict zone) {
    static int (*real)(struct timeval *, void *);
    if (!real) real = dlsym(RTLD_NEXT, "gettimeofday");
    return shift_tv(real(t, zone), t);
}
time_t time(time_t *out) {
    struct timespec t;
    clock_gettime(CLOCK_REALTIME, &t);
    if (out) *out = t.tv_sec;
    return t.tv_sec;
}
#endif
