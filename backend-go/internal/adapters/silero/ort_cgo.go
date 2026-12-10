//go:build cgo && onnxruntime

package silero

/*
#cgo LDFLAGS: -lonnxruntime
#include <stdlib.h>
#include <onnxruntime_c_api.h>

typedef struct {
	const OrtApi *api;
	OrtEnv *env;
	OrtSession *session;
	OrtMemoryInfo *mem;
} omi_vad;

static const char *omi_ort_version(void) { return OrtGetApiBase()->GetVersionString(); }

static int omi_status_code(OrtStatus *s) { return (int)OrtGetApiBase()->GetApi(ORT_API_VERSION)->GetErrorCode(s); }
static const char *omi_status_message(OrtStatus *s) { return OrtGetApiBase()->GetApi(ORT_API_VERSION)->GetErrorMessage(s); }
static void omi_status_free(OrtStatus *s) { OrtGetApiBase()->GetApi(ORT_API_VERSION)->ReleaseStatus(s); }

static void omi_vad_close(omi_vad *v) {
	if (v == NULL) return;
	if (v->mem != NULL) v->api->ReleaseMemoryInfo(v->mem);
	if (v->session != NULL) v->api->ReleaseSession(v->session);
	if (v->env != NULL) v->api->ReleaseEnv(v->env);
	free(v);
}

// omi_vad_open creates a session as local_vad._get_ort_session does: one intra-op and one
// inter-op thread, sequential execution, warnings suppressed, default (full) graph
// optimization, CPU execution provider. One difference: the CPU memory arena is off. Every
// session in the process runs on this one session, and the arena's lock serialized them
// (8 concurrent streams ran 2.3x one stream's rate with it, 6.9x without). It changes where
// intermediate tensors live, not what is computed; the parity test holds either way.
// Both fields of the result are NULL when the API version is unsupported.
typedef struct {
	omi_vad *vad;
	OrtStatus *status;
} omi_vad_opened;

static omi_vad_opened omi_vad_open(const unsigned char *model, size_t len) {
	omi_vad_opened r = {NULL, NULL};
	const OrtApi *api = OrtGetApiBase()->GetApi(ORT_API_VERSION);
	if (api == NULL) return r;
	omi_vad *v = calloc(1, sizeof(omi_vad));
	if (v == NULL) {
		r.status = api->CreateStatus(ORT_FAIL, "out of memory");
		return r;
	}
	v->api = api;
	OrtSessionOptions *opts = NULL;
	OrtStatus *s = api->CreateEnv(ORT_LOGGING_LEVEL_ERROR, "silero", &v->env);
	if (s == NULL) s = api->CreateSessionOptions(&opts);
	if (s == NULL) s = api->SetIntraOpNumThreads(opts, 1);
	if (s == NULL) s = api->SetInterOpNumThreads(opts, 1);
	if (s == NULL) s = api->SetSessionExecutionMode(opts, ORT_SEQUENTIAL);
	if (s == NULL) s = api->SetSessionLogSeverityLevel(opts, 3);
	if (s == NULL) s = api->DisableCpuMemArena(opts);
	if (s == NULL) s = api->CreateSessionFromArray(v->env, (const void *)model, len, opts, &v->session);
	if (s == NULL) s = api->CreateCpuMemoryInfo(OrtDeviceAllocator, OrtMemTypeDefault, &v->mem);
	if (opts != NULL) api->ReleaseSessionOptions(opts);
	if (s != NULL) {
		omi_vad_close(v);
		r.status = s;
		return r;
	}
	r.vad = v;
	return r;
}

// omi_vad_run scores one window. input is 576 floats (context then window), state the 256
// floats of recurrent state; the new state goes to state_out and the probability to prob.
// The tensors wrap the caller's buffers for this call only and are released before return.
static OrtStatus *omi_vad_run(omi_vad *v, float *input, float *state, float *state_out, float *prob) {
	const OrtApi *api = v->api;
	int64_t sr = 16000;
	const int64_t input_shape[2] = {1, 576};
	const int64_t state_shape[3] = {2, 1, 128};
	const int64_t prob_shape[2] = {1, 1};
	const int64_t scalar_shape[1] = {1};
	OrtValue *in[3] = {NULL, NULL, NULL};
	OrtValue *out[2] = {NULL, NULL};
	const ONNXTensorElementDataType f32 = ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT;
	OrtStatus *s = api->CreateTensorWithDataAsOrtValue(v->mem, input, 576 * sizeof(float), input_shape, 2, f32, &in[0]);
	if (s == NULL) s = api->CreateTensorWithDataAsOrtValue(v->mem, state, 256 * sizeof(float), state_shape, 3, f32, &in[1]);
	if (s == NULL) s = api->CreateTensorWithDataAsOrtValue(v->mem, &sr, sizeof(sr), scalar_shape, 0, ONNX_TENSOR_ELEMENT_DATA_TYPE_INT64, &in[2]);
	if (s == NULL) s = api->CreateTensorWithDataAsOrtValue(v->mem, prob, sizeof(float), prob_shape, 2, f32, &out[0]);
	if (s == NULL) s = api->CreateTensorWithDataAsOrtValue(v->mem, state_out, 256 * sizeof(float), state_shape, 3, f32, &out[1]);
	if (s == NULL) {
		const char *in_names[3] = {"input", "state", "sr"};
		const char *out_names[2] = {"output", "stateN"};
		s = api->Run(v->session, NULL, in_names, (const OrtValue *const *)in, 3, out_names, 2, out);
	}
	for (int i = 0; i < 3; i++) if (in[i] != NULL) api->ReleaseValue(in[i]);
	for (int i = 0; i < 2; i++) if (out[i] != NULL) api->ReleaseValue(out[i]);
	return s;
}
*/
import "C"

import (
	"fmt"
	"runtime"
	"sync"
)

// Model is one onnxruntime session over the pinned model, shared by every stream in the
// process. onnxruntime runs one session from many threads at once; the recurrent state is
// the stream's, passed in on each call.
type Model struct {
	// mu is held for reading by each inference and for writing by Close, so Close waits for
	// inferences in flight and no inference starts on a freed session.
	mu      sync.RWMutex
	vad     *C.omi_vad
	cleanup runtime.Cleanup
}

// ORTError is a failure onnxruntime reported, with its OrtErrorCode.
type ORTError struct {
	Code    int
	Message string
}

func (e *ORTError) Error() string {
	return fmt.Sprintf("silero: onnxruntime error %d: %s", e.Code, e.Message)
}

func statusError(s *C.OrtStatus) error {
	if s == nil {
		return nil
	}
	defer C.omi_status_free(s)
	return &ORTError{Code: int(C.omi_status_code(s)), Message: C.GoString(C.omi_status_message(s))}
}

// NewModel verifies model against ModelSHA256 and creates its session. Close it at shutdown;
// an unreachable model that was never closed is freed by the garbage collector as a
// backstop only.
func NewModel(model []byte) (*Model, error) {
	if err := VerifyModelBytes(model); err != nil {
		return nil, err
	}
	opened := C.omi_vad_open((*C.uchar)(&model[0]), C.size_t(len(model)))
	runtime.KeepAlive(model)
	if err := statusError(opened.status); err != nil {
		return nil, err
	}
	vad := opened.vad
	if vad == nil {
		return nil, &ORTError{Code: -1, Message: "onnxruntime does not support API version " + Version()}
	}
	m := &Model{vad: vad}
	m.cleanup = runtime.AddCleanup(m, closeVAD, vad)
	return m, nil
}

func closeVAD(vad *C.omi_vad) { C.omi_vad_close(vad) }

// infer runs the model on t.input and t.state, writing t.next and t.prob. The buffers are
// Go memory holding no pointers, which onnxruntime reads and writes only during the call.
func (m *Model) infer(t *tensors) error {
	if m == nil {
		return ErrClosed
	}
	m.mu.RLock()
	defer m.mu.RUnlock()
	if m.vad == nil {
		return ErrClosed
	}
	return statusError(C.omi_vad_run(m.vad,
		(*C.float)(&t.input[0]), (*C.float)(&t.state[0]), (*C.float)(&t.next[0]), (*C.float)(&t.prob)))
}

// Close frees the session after any inference in flight. Later inferences return ErrClosed.
func (m *Model) Close() error {
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.vad == nil {
		return nil
	}
	m.cleanup.Stop()
	C.omi_vad_close(m.vad)
	m.vad = nil
	return nil
}

// Version is the linked onnxruntime's version, which the parity fixtures record.
func Version() string { return C.GoString(C.omi_ort_version()) }
