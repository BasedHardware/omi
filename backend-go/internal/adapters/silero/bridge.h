#include <stddef.h>

typedef struct Silero Silero;
Silero *silero_open(const void *model, size_t size);
void silero_close(Silero *silero);
int silero_run(const Silero *silero, float *input, float *state, float *probability);
