//go:build cgo && silero

#include <onnxruntime_c_api.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#include "bridge.h"

struct Silero {
    const OrtApi *api;
    OrtEnv *env;
    OrtSession *session;
    OrtMemoryInfo *cpu;
};

static int failed(const OrtApi *api, OrtStatus *status) {
    if (!status) return 0;
    api->ReleaseStatus(status);
    return 1;
}

Silero *silero_open(const void *model, size_t size) {
    const OrtApi *api = OrtGetApiBase()->GetApi(19);
    if (!api) return NULL;
    Silero *silero = calloc(1, sizeof(*silero));
    if (!silero) return NULL;
    silero->api = api;
    OrtSessionOptions *opts = NULL;
    if (failed(api, api->CreateEnv(ORT_LOGGING_LEVEL_ERROR, "silero", &silero->env)) ||
        failed(api, api->CreateSessionOptions(&opts)) ||
        failed(api, api->SetIntraOpNumThreads(opts, 1)) ||
        failed(api, api->SetInterOpNumThreads(opts, 1)) ||
        failed(api, api->SetSessionExecutionMode(opts, ORT_SEQUENTIAL)) ||
        failed(api, api->CreateSessionFromArray(silero->env, model, size, opts, &silero->session)) ||
        failed(api, api->CreateCpuMemoryInfo(OrtArenaAllocator, OrtMemTypeDefault, &silero->cpu))) {
        api->ReleaseSessionOptions(opts);
        silero_close(silero);
        return NULL;
    }
    api->ReleaseSessionOptions(opts);
    return silero;
}

void silero_close(Silero *silero) {
    silero->api->ReleaseMemoryInfo(silero->cpu);
    silero->api->ReleaseSession(silero->session);
    silero->api->ReleaseEnv(silero->env);
    free(silero);
}

int silero_run(const Silero *silero, float *input, float *state, float *probability) {
    const OrtApi *api = silero->api;
    static const char *const inputs[] = {"input", "state", "sr"};
    static const char *const outputs[] = {"output", "stateN"};
    static const int64_t input_shape[] = {1, 576};
    static const int64_t state_shape[] = {2, 1, 128};
    int64_t rate = 16000;
    OrtValue *in[3] = {NULL};
    OrtValue *out[2] = {NULL};
    void *prob = NULL, *next = NULL;
    int error =
        failed(api, api->CreateTensorWithDataAsOrtValue(silero->cpu, input, 576 * sizeof(float),
            input_shape, 2, ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &in[0])) ||
        failed(api, api->CreateTensorWithDataAsOrtValue(silero->cpu, state, 256 * sizeof(float),
            state_shape, 3, ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &in[1])) ||
        failed(api, api->CreateTensorWithDataAsOrtValue(silero->cpu, &rate, sizeof(rate),
            NULL, 0, ONNX_TENSOR_ELEMENT_DATA_TYPE_INT64, &in[2])) ||
        failed(api, api->Run(silero->session, NULL, inputs, (const OrtValue *const *)in, 3, outputs, 2, out)) ||
        failed(api, api->GetTensorMutableData(out[0], &prob)) ||
        failed(api, api->GetTensorMutableData(out[1], &next));
    if (!error) {
        memcpy(probability, prob, sizeof(float));
        memcpy(state, next, 256 * sizeof(float));
    }
    for (int i = 0; i < 3; i++) api->ReleaseValue(in[i]);
    for (int i = 0; i < 2; i++) api->ReleaseValue(out[i]);
    return error;
}
