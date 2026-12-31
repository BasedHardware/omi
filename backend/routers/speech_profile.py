import os
import uuid

import av

from fastapi import APIRouter, UploadFile, Depends, HTTPException
from pydantic import BaseModel
from pydub import AudioSegment

from database.redis_db import set_speech_profile_duration
from database.users import set_user_speaker_embedding
from utils.other import endpoints as auth
from utils.other.storage import upload_profile_audio
from utils.multipart import MultipartMaxPartSizeRoute, SPEECH_PROFILE_MAX_PART_SIZE, max_part_size
from utils.stt.speaker_embedding import extract_embedding
from utils.stt.streaming import is_stt_available
from utils.stt.vad import apply_vad_for_speech_profile, VADEmptyError
import logging

logger = logging.getLogger(__name__)

router = APIRouter(route_class=MultipartMaxPartSizeRoute)


class SpeechProfileUploadResponse(BaseModel):
    url: str


class SttAvailabilityResponse(BaseModel):
    available: bool


@router.get('/v3/speech-profile/stt-availability', tags=['v3'], response_model=SttAvailabilityResponse)
def get_speech_profile_stt_availability(uid: str = Depends(auth.get_current_user_uid)):
    """Pre-flight check the client uses before entering the recording UI, so a
    known-down streaming primary (whichever provider STT_SERVICE_MODELS
    currently leads with) surfaces as an upfront error dialog instead of a
    dead recording screen with no questions/progress.
    """
    return {'available': is_stt_available()}


# ******************************************
# ************* UPLOAD SAMPLE **************
# ******************************************

# Consist of bytes (for initiating deepgram)
# and audio itself, which post-processing embeds for speaker identification


@router.post('/v3/upload-audio', tags=['v3'], response_model=SpeechProfileUploadResponse)
@max_part_size(SPEECH_PROFILE_MAX_PART_SIZE)
def upload_profile(file: UploadFile, uid: str = Depends(auth.get_current_user_uid)):
    # Server-chosen, per-request path: no request value (client filename or uid) reaches
    # it, and overlapping uploads for one user never share a file.
    os.makedirs('_temp/speech_profile', exist_ok=True)
    file_path = f"_temp/speech_profile/{uuid.uuid4().hex}.wav"
    try:
        with open(file_path, 'wb') as f:
            f.write(file.file.read())
        return _store_profile_sample(uid, file_path)
    finally:
        try:
            os.remove(file_path)
        except FileNotFoundError:
            pass


def _store_profile_sample(uid: str, file_path: str):
    try:
        aseg = AudioSegment.from_wav(file_path)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid audio file: must be a valid 16kHz WAV.")
    if aseg.frame_rate != 16000:
        raise HTTPException(status_code=400, detail="Invalid codec, must be opus 16khz.")

    # Upper bound must stay >= the app's onboarding recording cap (maxDuration = 150 in
    # app/lib/providers/speech_profile_provider.dart) plus headroom: a 120s cap rejected
    # ~28% of prod onboarding uploads (users whose Q&A ran past 2 minutes).
    if aseg.duration_seconds < 5 or aseg.duration_seconds > 180:
        raise HTTPException(status_code=400, detail="Audio duration is invalid (must be 5-180 seconds)")

    try:
        apply_vad_for_speech_profile(file_path)
    except VADEmptyError:
        raise HTTPException(status_code=400, detail="Audio is empty")

    # Write-ahead: Cache exact duration after VAD processing (use av for fast header-only read)
    with av.open(file_path) as container:
        duration = (float(container.duration) / av.time_base) + 5 if container.duration else 0

    # Extract before upload so a 200 means the same embedding stack used for
    # live/post-process matching actually stored a voiceprint (#12765).
    try:
        embedding = extract_embedding(file_path)
    except Exception as e:
        logger.error(f"Speech profile: failed to extract speaker embedding for {uid}: {e}")
        raise HTTPException(status_code=503, detail="Failed to extract speaker embedding") from e

    # Persist the voiceprint before overwriting GCS audio. A Firestore miss
    # must not leave a new profile blob live without a matching embedding.
    try:
        set_user_speaker_embedding(uid, embedding.flatten().tolist())
    except Exception as e:
        logger.error(f"Speech profile: failed to store speaker embedding for {uid}: {e}")
        raise HTTPException(status_code=503, detail="Failed to store speaker embedding") from e

    url = upload_profile_audio(file_path, uid)
    # Cache the duration only once the profile blob is actually stored: a failed
    # overwrite must not leave the cache describing an upload that never landed.
    set_speech_profile_duration(uid, duration)
    logger.info("Speech profile: stored speaker embedding for %s", uid)

    return {"url": url}
