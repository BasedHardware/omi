"""Cohere's decoder stays automatic. Only the CTC clock aligner sees character boundaries."""

from importlib import import_module
import inspect
import sys

from omi_logging import configure_logging
from utils.batch_pipeline.cohere_text import alignment_text

configure_logging('batch-pipeline-worker-cohere-vllm', default_format='text')

VERSION = '0.1.dev24841+g5d531f7f1'


def install_alignment(module, version):
    aligner = getattr(module, 'CohereASRWordAligner', None)
    if version != VERSION or not inspect.isclass(aligner) or '__call__' not in vars(aligner):
        raise RuntimeError('Cohere CTC aligner missing or vLLM revision changed. Requalify the image.')
    if len(inspect.signature(aligner.__call__).parameters) != 4:
        raise RuntimeError('Cohere CTC aligner signature changed')

    class CharacterAligner(aligner):
        def __call__(self, text, scores, language):
            return super().__call__(alignment_text(text), scores, 'en')

    module.CohereASRWordAligner = CharacterAligner


def main():
    cli = import_module('vllm.entrypoints.cli.main')
    install_alignment(import_module('vllm.model_executor.models.cohere_asr'), import_module('vllm').__version__)
    if sys.argv[1:] == ['--check']:
        return
    sys.argv[1:] = [
        'serve',
        '/opt/cohere-model',
        '--host',
        '127.0.0.1',
        '--port',
        '8000',
        '--served-model-name',
        'cohere',
        '--dtype',
        'bfloat16',
        '--max-num-seqs',
        '16',
        '--max-num-batched-tokens',
        '8192',
        '--gpu-memory-utilization',
        # KV cache peaked at 4.5% during the 55 audio-h/h Asia peak (100% live); 0.36 reclaims ~2.7 GiB VRAM while keeping ~3.8 GiB (>12x peak) KV headroom.
        '0.36',
        '--kernel-config',
        '{"ir_op_priority":{"rms_norm":["vllm_c","native"],"fused_add_rms_norm":["vllm_c","native"]}}',
        '--compilation-config',
        '{"custom_ops":["none","+rotary_embedding","+silu_and_mul"],'
        '"max_cudagraph_capture_size":16,"decode_cudagraph_capture_request_sizes":[1,2,4,8,16]}',
    ]
    return cli.main()


if __name__ == '__main__':
    sys.exit(main())
