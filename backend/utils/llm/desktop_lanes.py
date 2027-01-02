"""Per-platform pauses for desktop assistants. Existing clients keep their normal behavior by default."""

from collections.abc import Mapping

from fastapi import HTTPException

from config.refactor_modes import default_off
from utils.llm.desktop_reservation_policy import identified_macos_build
from utils.llm.screen_task_eligibility import task_extraction_request

MACOS_TASKS_PAUSED_ENV = 'OMI_MACOS_TASKS_PAUSED'
WINDOWS_TASKS_PAUSED_ENV = 'OMI_WINDOWS_TASKS_PAUSED'
MACOS_SUGGESTIONS_PAUSED_ENV = 'OMI_MACOS_SUGGESTIONS_PAUSED'
WINDOWS_FOCUS_PAUSED_ENV = 'OMI_WINDOWS_FOCUS_PAUSED'


def _platform(headers: Mapping[str, str]) -> str:
    platform = headers.get('x-omi-client-platform') or headers.get('x-app-platform')
    if platform and platform.strip().lower() in {'macos', 'windows', 'linux'}:
        return platform.strip().lower()
    if identified_macos_build(headers) is not None:
        return 'macos'
    if headers.get('user-agent', '').lower().startswith('omi-windows/'):
        return 'windows'
    return ''


def _tasks_paused(platform: str) -> bool:
    if platform == 'macos':
        return default_off(MACOS_TASKS_PAUSED_ENV)
    if platform == 'windows':
        return default_off(WINDOWS_TASKS_PAUSED_ENV)
    if platform == 'linux':
        return False
    # Older clients may omit platform identity. Apply the same conservative
    # policy to admission, the gate and both proxy transports.
    return default_off(MACOS_TASKS_PAUSED_ENV) or default_off(WINDOWS_TASKS_PAUSED_ENV)


def gate_paused(headers: Mapping[str, str]) -> bool:
    return _tasks_paused(_platform(headers))


def enforce_lane(headers: Mapping[str, str], action: str, body: bytes) -> None:
    if action not in {'generateContent', 'streamGenerateContent'}:
        return
    lane = headers.get('x-omi-lane', '').strip().lower()
    platform = _platform(headers)
    if lane == 'suggestions' and platform in {'macos', ''}:
        paused = default_off(MACOS_SUGGESTIONS_PAUSED_ENV)
    elif lane == 'focus' and platform in {'windows', ''}:
        paused = default_off(WINDOWS_FOCUS_PAUSED_ENV)
    else:
        paused = _tasks_paused(platform) and (
            lane == 'task_extraction' or 'x-omi-screen-task-gate' in headers or task_extraction_request(action, body)
        )
    if paused:
        raise HTTPException(status_code=409, detail={'error': 'lane_paused'}, headers={'X-Omi-Retryable': 'false'})
