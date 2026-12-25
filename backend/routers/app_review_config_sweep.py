"""Internal endpoints for the app-review visibility lifecycle."""

from __future__ import annotations

import hmac
import re
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from database._client import get_firestore_client
from database.announcements import compare_versions
from database.firestore_read_origin import read_origin
from database.firestore_retry import within
from services.app_review_config_lifecycle import (
    SubmissionConfigConflict,
    StoreCredentialsUnavailable,
    is_recent_submission_timestamp,
    load_submission_token,
    run_app_review_config_sweep,
    submit_review_version,
)
from utils.cloud_tasks import verify_cloud_tasks_oidc
from utils.other.endpoints import rate_limit_dependency

router = APIRouter()
_VERSION_PATTERN = re.compile(r'^(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)$')
_VERSION_CODE_PATTERN = re.compile(r'^[1-9][0-9]{0,9}$')


class ReviewSubmission(BaseModel):
    model_config = ConfigDict(extra='forbid')

    platform: Literal['ios', 'android']
    version: str = Field(min_length=5, max_length=32)
    version_code: str | None = Field(default=None, min_length=1, max_length=10)
    submitted_at: datetime

    @model_validator(mode='after')
    def validate_identity(self) -> 'ReviewSubmission':
        if not _VERSION_PATTERN.fullmatch(self.version):
            raise ValueError('version must be X.Y.Z')
        if self.submitted_at.tzinfo is None or self.submitted_at.utcoffset() is None:
            raise ValueError("submitted_at must include a timezone")
        if self.platform == 'android':
            if self.version_code is None or not _VERSION_CODE_PATTERN.fullmatch(self.version_code):
                raise ValueError('Android submission requires a positive numeric version_code')
        elif self.version_code is not None:
            raise ValueError('version_code is only valid for Android submissions')
        return self


def _require_submission_token(submission_token: str | None) -> None:
    if not submission_token:
        raise HTTPException(status_code=401, detail='invalid submission token')
    try:
        expected = load_submission_token()
    except StoreCredentialsUnavailable:
        # Keep unavailable credentials indistinguishable from rejected credentials on this public route.
        raise HTTPException(status_code=401, detail='invalid submission token') from None
    if not hmac.compare_digest(submission_token.encode('utf-8'), expected.encode('utf-8')):
        raise HTTPException(status_code=401, detail='invalid submission token')


class IOSVisibilityCheck(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)

    version: str = Field(max_length=32, pattern=_VERSION_PATTERN.pattern)
    build: str = Field(pattern=_VERSION_CODE_PATTERN.pattern)


@router.post(
    '/v2/internal/app-review-config/ios-visibility',
    include_in_schema=False,
    dependencies=[
        Depends(rate_limit_dependency("app_review_ios_visibility", requests_per_window=30, window_seconds=60))
    ],
)
def ios_visibility(
    body: IOSVisibilityCheck,
    submission_token: str | None = Header(default=None, alias='X-Review-Config-Token'),
):
    _require_submission_token(submission_token)
    # Admission needs a fresh, authoritative answer. The serving cache fails open on read errors.
    try:
        snapshot = (
            get_firestore_client()
            .collection('app_review_config')
            .document('ios')
            .get(field_paths=['hidden_versions'], **within(5))
        )
        config = snapshot.to_dict()
        if not snapshot.exists or not isinstance(config, dict):
            raise ValueError
        hidden = config.get('hidden_versions', [])
        if not isinstance(hidden, list) or not all(isinstance(item, str) for item in hidden):
            raise ValueError
        exact = f'{body.version}+{body.build}'
        return {'hidden': any(compare_versions(exact, item.strip()) == 0 for item in hidden if item.strip())}
    except Exception:
        raise HTTPException(status_code=503, detail='iOS visibility unavailable') from None


@router.post(
    '/v2/internal/app-review-config/submissions',
    include_in_schema=False,
    dependencies=[
        Depends(
            rate_limit_dependency(
                "app_review_config_submission",
                requests_per_window=10,
                window_seconds=60,
            )
        )
    ],
)
def record_review_submission(
    body: ReviewSubmission,
    submission_token: str | None = Header(default=None, alias='X-Review-Config-Token'),
):
    _require_submission_token(submission_token)
    if not is_recent_submission_timestamp(body.submitted_at):
        raise HTTPException(status_code=409, detail="submission receipt is stale")
    try:
        return submit_review_version(body.platform, body.version, body.version_code)
    except SubmissionConfigConflict:
        raise HTTPException(status_code=409, detail="submission lease changed; retry receipt") from None


@router.post('/v2/app-review-config/sweep', include_in_schema=False)
@read_origin('job:app_review_config_sweep')
def sweep_app_review_config(_retry_count: int = Depends(verify_cloud_tasks_oidc)):
    return run_app_review_config_sweep()
