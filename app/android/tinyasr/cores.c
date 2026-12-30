// Only file_next runs inference. Restore the VM thread's affinity before
// returning to Dart, including when the isolate migrates between calls.
#define _GNU_SOURCE
#include "tinyasr.h"
#ifdef __ANDROID__
#include <sched.h>
#include <stdio.h>

static cpu_set_t fastest;

static void find_fastest(void) {
    int capacity[CPU_SETSIZE] = {0}, max = 0;
    for (int i = 0; i < CPU_SETSIZE; i++) {
        char path[80];
        snprintf(path, sizeof path, "/sys/devices/system/cpu/cpu%d/cpu_capacity", i);
        FILE *file = fopen(path, "r");
        if (!file) break;
        if (fscanf(file, "%d", &capacity[i]) != 1) capacity[i] = 0;
        fclose(file);
        if (capacity[i] > max) max = capacity[i];
    }
    for (int i = 0; max && i < CPU_SETSIZE; i++) {
        if (capacity[i] * 10 >= max * 9) CPU_SET(i, &fastest);
    }
}

#include <pthread.h>
static int pin(cpu_set_t *original) {
    static pthread_once_t once = PTHREAD_ONCE_INIT;
    pthread_once(&once, find_fastest);
    if (sched_getaffinity(0, sizeof *original, original)) return 0;
    cpu_set_t allowed;
    CPU_AND(&allowed, original, &fastest);
    int n = CPU_COUNT(&allowed);
    return n && !sched_setaffinity(0, sizeof allowed, &allowed) ? n : 0;
}
#endif

void omi_tinyasr_threads(tinyasr_models *models) {
#ifdef __ANDROID__
    cpu_set_t original;
    int n = pin(&original);
    if (n) sched_setaffinity(0, sizeof original, &original);
    tinyasr_set_threads(models, n ? n : 1);
#else
    tinyasr_set_threads(models, 1);
#endif
}

const char *omi_tinyasr_next(tinyasr_file *file) {
#ifdef __ANDROID__
    cpu_set_t original;
    int n = pin(&original);
    const char *result = tinyasr_file_next(file);
    if (n) sched_setaffinity(0, sizeof original, &original);
    return result;
#else
    return tinyasr_file_next(file);
#endif
}
