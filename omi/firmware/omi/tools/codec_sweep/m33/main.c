/*
 * Cortex-M33 instruction, stack and state-size probe for the firmware's Opus,
 * run in QEMU (mps2-an505). QEMU counts instructions, not cycles: it has no
 * flash wait states, cache or nRF5340 timing. Use the ratios to rank settings;
 * never quote them as nRF5340 CPU or battery numbers.
 */
#include <stdint.h>
#include <string.h>

#include "config.h"
#include "opus.h"

#define FRAME 320
#define STACK_WORDS (40000 / 4)

extern const int16_t _pcm_start[], _pcm_end[];
static __attribute__((aligned(8))) uint8_t state[16384];
static __attribute__((aligned(8))) uint32_t stack[STACK_WORDS];
static uint8_t packet[160];
static uint32_t total, peak, bytes, frames;
static int cfg[4];

#define SYST_CSR (*(volatile uint32_t *) 0xE000E010)
#define SYST_RVR (*(volatile uint32_t *) 0xE000E014)
#define SYST_CVR (*(volatile uint32_t *) 0xE000E018)
#define CPACR (*(volatile uint32_t *) 0xE000ED88)

static int semihost(int op, const void *arg)
{
    register int r0 __asm__("r0") = op;
    register const void *r1 __asm__("r1") = arg;
    __asm__ volatile("bkpt 0xab" : "+r"(r0) : "r"(r1) : "memory");
    return r0;
}

static void put_uint(uint32_t v)
{
    char s[12];
    int i = 11;
    s[i] = 0;
    do {
        s[--i] = (char) ('0' + v % 10);
        v /= 10;
    } while (v);
    semihost(4, s + i);
    semihost(4, " ");
}

static void die(int code)
{
    semihost(4, "FAIL ");
    put_uint((uint32_t) (code < 0 ? -code : code));
    semihost(4, "\n");
    semihost(0x18, (void *) 0x20026);
    for (;;) {}
}

static __attribute__((noinline)) void encode_all(void)
{
    OpusEncoder *st = (OpusEncoder *) state;
    int err = opus_encoder_init(st, 16000, 1, cfg[0]);
    err |= opus_encoder_ctl(st, OPUS_SET_BITRATE(cfg[1]));
    err |= opus_encoder_ctl(st, OPUS_SET_VBR(1));
    err |= opus_encoder_ctl(st, OPUS_SET_VBR_CONSTRAINT(0));
    err |= opus_encoder_ctl(st, OPUS_SET_COMPLEXITY(cfg[2]));
    err |= opus_encoder_ctl(st, OPUS_SET_SIGNAL(OPUS_SIGNAL_VOICE));
    err |= opus_encoder_ctl(st, OPUS_SET_LSB_DEPTH(16));
    err |= opus_encoder_ctl(st, OPUS_SET_DTX(cfg[3]));
    err |= opus_encoder_ctl(st, OPUS_SET_INBAND_FEC(0));
    err |= opus_encoder_ctl(st, OPUS_SET_PACKET_LOSS_PERC(0));
    if (err) {
        die(err);
    }
    total = peak = bytes = frames = 0;
    for (const int16_t *p = _pcm_start; p + FRAME <= _pcm_end; p += FRAME) {
        SYST_CVR = 0;
        uint32_t t0 = SYST_CVR;
        int n = opus_encode(st, p, FRAME, packet, sizeof(packet));
        uint32_t ticks = (t0 - SYST_CVR) & 0xFFFFFF;
        if (n < 0) {
            die(n);
        }
        total += ticks;
        peak = ticks > peak ? ticks : peak;
        bytes += (uint32_t) n;
        frames++;
    }
}

static __attribute__((naked, noinline)) void on_stack(void (*fn)(void), uint32_t *top)
{
    __asm__ volatile("push {r4, lr}\n mov r4, sp\n mov sp, r1\n blx r0\n mov sp, r4\n pop {r4, pc}\n");
}

static void run(int app, int bitrate, int complexity, int dtx)
{
    cfg[0] = app;
    cfg[1] = bitrate;
    cfg[2] = complexity;
    cfg[3] = dtx;
    memset(stack, 0xA5, sizeof(stack));
    on_stack(encode_all, stack + STACK_WORDS);
    uint32_t unused = 0;
    while (unused < STACK_WORDS && stack[unused] == 0xA5A5A5A5U) {
        unused++;
    }
    /* RESULT app bitrate complexity dtx state stack mean_ticks peak_ticks bytes frames
     * One tick is 50 instructions: a 20 MHz SysTick against 1 ns per instruction. */
    semihost(4, "RESULT ");
    put_uint((uint32_t) app);
    put_uint((uint32_t) bitrate);
    put_uint((uint32_t) complexity);
    put_uint((uint32_t) dtx);
    put_uint((uint32_t) opus_encoder_get_size(1));
    put_uint(sizeof(stack) - unused * 4U);
    put_uint(total / frames);
    put_uint(peak);
    put_uint(bytes);
    put_uint(frames);
    semihost(4, "\n");
}

int main(void)
{
    SYST_RVR = 0xFFFFFF;
    SYST_CVR = 0;
    SYST_CSR = 5;
#if CONFIG_OPUS_MODE == CONFIG_OPUS_MODE_CELT
    const int app = OPUS_APPLICATION_RESTRICTED_LOWDELAY;
#else
    const int app = OPUS_APPLICATION_VOIP;
#endif
    static const int rates[] = {12000, 16000, 20000, 24000, 32000};
    static const int complexities[] = {0, 1, 3, 5};
    for (int r = 0; r < 5; r++) {
        for (int c = 0; c < 4; c++) {
            run(app, rates[r], complexities[c], 0);
        }
    }
    semihost(0x18, (void *) 0x20026);
    for (;;) {}
}

extern uint32_t _stack_top, _sbss, _ebss, _sdata, _edata, _sidata;

__attribute__((noreturn)) void Reset_Handler(void)
{
    CPACR |= 0xFU << 20;
    __asm__ volatile("dsb\n isb");
    memcpy(&_sdata, &_sidata, (size_t) ((uint8_t *) &_edata - (uint8_t *) &_sdata));
    memset(&_sbss, 0, (size_t) ((uint8_t *) &_ebss - (uint8_t *) &_sbss));
    main();
    for (;;) {}
}

static void Fault_Handler(void)
{
    die(999);
}

__attribute__((section(".vectors"), used)) static const void *const vectors[16] = {
    &_stack_top,
    (void *) Reset_Handler,
    (void *) Fault_Handler,
    (void *) Fault_Handler,
    (void *) Fault_Handler,
    (void *) Fault_Handler,
    (void *) Fault_Handler,
    (void *) Fault_Handler,
};
