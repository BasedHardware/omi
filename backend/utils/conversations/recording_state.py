"""Go publication checkpoints on the conversation read model."""

from config.refactor_modes import default_on

STEPS = {
    'open': '',
    'sealed': 'transcribing',
    'transcribing': 'transcribing',
    'held': 'transcribing',
    'words_saved': 'writing_notes',
    'visible': 'ready',
    'silent': 'noise',
    'no_audio': 'noise',
    'failed': 'failed',
    'erased': '',
}


def state(row):
    if default_on('GO_RECORDING_STATE_READS'):
        return row.get('go_recording_state')
    return None


def project(row):
    checkpoint = state(row)
    if checkpoint is None:
        return row
    step = STEPS.get(checkpoint)
    if not step:
        return row
    wire = {**row, 'home_step': step, 'allowance_held': checkpoint == 'held'}
    if checkpoint == 'held':
        wire['transcription_admission'] = 'allowance_held'
    if checkpoint == 'failed':
        wire.update(status='completed', tile_state='failed')
    return wire


def stage_summary(existing, write_data, stages):
    if stages and state(existing) == 'words_saved':
        write_data['go_recording_state'] = 'visible' if 'done' in stages else 'silent'


def owns_audio(row):
    """A Python summary or orphan sweep cannot resolve Go audio work."""
    return state(row) in ('sealed', 'transcribing', 'held', 'failed')
