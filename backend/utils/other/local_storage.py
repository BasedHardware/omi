"""GCS client construction, plus the filesystem storage adapter used only by the owned local dev harness."""

from __future__ import annotations

import json
import base64
import google_crc32c
import uuid
from dataclasses import dataclass
import logging
import os
import shutil
import threading
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Iterable
from urllib.parse import quote
from config.record_wal_storage import private_archive_bucket
from utils.other.owned_paths import owned_scratch_path
from utils.other.private_sync_get_metrics import instrument_storage_session

from google.cloud import storage
from google.cloud.exceptions import NotFound
from google.api_core.exceptions import PreconditionFailed
from google.oauth2 import service_account

if os.name == 'nt':
    import msvcrt

    def _lock_file(file) -> None:
        file.seek(0)
        while True:
            try:
                msvcrt.locking(file.fileno(), msvcrt.LK_LOCK, 1)
                return
            except PermissionError:
                # LK_LOCK retries for about ten seconds before reporting
                # contention. Match flock's blocking behavior across that bound.
                continue

else:
    import fcntl

    def _lock_file(file) -> None:
        fcntl.flock(file, fcntl.LOCK_EX)


LOCAL_STORAGE_ROOT_ENV = 'OMI_LOCAL_STORAGE_ROOT'
LOCAL_STORAGE_BASE_URL_ENV = 'OMI_LOCAL_STORAGE_BASE_URL'
HARNESS_STATE_ROOT_ENV = 'OMI_HARNESS_STATE_ROOT'


def _contained_path(root: Path, value: str, *, label: str) -> Path:
    candidate = Path(value).expanduser().resolve()
    if candidate == root or root not in candidate.parents:
        raise RuntimeError(f'{label} must be a child of {root}')
    return candidate


def local_storage_root_from_env() -> Path | None:
    """Return the validated harness storage root, or ``None`` when disabled."""

    raw_root = os.environ.get(LOCAL_STORAGE_ROOT_ENV, '').strip()
    if not raw_root:
        return None

    raw_state_root = os.environ.get(HARNESS_STATE_ROOT_ENV, '').strip()
    if not raw_state_root:
        raise RuntimeError(f'{LOCAL_STORAGE_ROOT_ENV} requires {HARNESS_STATE_ROOT_ENV}')

    project_id = (os.environ.get('FIREBASE_PROJECT_ID') or '').strip()
    if not project_id.startswith('demo-') or not os.environ.get('FIRESTORE_EMULATOR_HOST'):
        raise RuntimeError(f'{LOCAL_STORAGE_ROOT_ENV} is allowed only with the owned local emulator harness')

    state_root = Path(raw_state_root).expanduser().resolve()
    return _contained_path(state_root, raw_root, label=LOCAL_STORAGE_ROOT_ENV)


def _safe_relative_path(value: str, *, label: str) -> PurePosixPath:
    path = PurePosixPath(value)
    if not value or path.is_absolute() or any(part in {'', '.', '..'} for part in path.parts):
        raise ValueError(f'Unsafe local storage {label}: {value!r}')
    return path


class LocalBlob:
    def __init__(self, bucket: 'LocalBucket', name: str, generation: int | None = None):
        self.bucket = bucket
        self.name = _safe_relative_path(name, label='blob name').as_posix()
        self.metadata = None
        self.cache_control = None
        self.content_type = None
        self._expected_generation = generation

    @property
    def generation(self) -> int | None:
        return self.path.stat().st_mtime_ns if self.path.is_file() else None

    @property
    def _metadata_path(self) -> Path:
        # Keep adapter metadata outside bucket listings and HTTP media paths.
        return self.bucket.root / '.metadata' / self.bucket.name / f'{self.name}.json'

    def _check_generation(self, requested: int | None = None) -> None:
        expected = requested if requested is not None else self._expected_generation
        if expected is not None and self.generation != int(expected):
            raise PreconditionFailed('local storage generation mismatch')

    @property
    def path(self) -> Path:
        return self.bucket.path.joinpath(*PurePosixPath(self.name).parts)

    @property
    def size(self) -> int | None:
        return self.path.stat().st_size if self.path.is_file() else None

    @property
    def crc32c(self) -> str | None:
        if not self.path.is_file():
            return None
        checksum = google_crc32c.value(self.path.read_bytes())
        return base64.b64encode(checksum.to_bytes(4, 'big')).decode()

    @property
    def public_url(self) -> str:
        return self.generate_signed_url()

    def exists(self, *_args, **_kwargs) -> bool:
        return self.path.is_file()

    def reload(self, *_args, **_kwargs) -> None:
        if not self.exists():
            raise NotFound(f'Local storage blob not found: {self.bucket.name}/{self.name}')
        self._check_generation()
        if self._metadata_path.exists():
            self.metadata = json.loads(self._metadata_path.read_text())

    def upload_from_filename(self, filename: str, *_args, **_kwargs) -> None:
        source = owned_scratch_path(filename, include_harness=True)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, self.path)

    def upload_from_file(self, file_obj, *args, **kwargs) -> None:
        # Same create-only/generation contract as upload_from_string.
        self.upload_from_string(file_obj.read(), *args, **kwargs)

    @property
    def metageneration(self) -> int | None:
        # GCS bumps this on every metadata change; the adapter's metadata file is the only one.
        if not self.path.is_file():
            return None
        return self._metadata_path.stat().st_mtime_ns if self._metadata_path.is_file() else 1

    def download_to_filename(self, filename: str, *_args, **_kwargs) -> None:
        if not self.exists():
            raise NotFound(f'Local storage blob not found: {self.bucket.name}/{self.name}')
        destination = Path(owned_scratch_path(filename, include_harness=True))
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.path, destination)

    def upload_from_string(self, data: bytes | str, content_type: str | None = None, *_args, **_kwargs) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.content_type = content_type
        # The offline adapter models GCS's create-only/generation contract. It
        # is not a production custodian: env guards restrict it to an owned
        # emulator harness, and a torn media/metadata write issues no receipt.
        match = _kwargs.get('if_generation_match')
        if match not in (None, 0):
            self._check_generation(int(match))
        try:
            with self.path.open('xb' if match == 0 else 'wb') as target:
                target.write(data.encode() if isinstance(data, str) else data)
        except FileExistsError as error:
            raise PreconditionFailed('local storage create-only object exists') from error
        self.patch()

    def _set_properties(self, properties):
        self.metadata = properties.get('metadata')
        self.content_type = properties.get('contentType')

    def create_resumable_upload_session(self, *, content_type, size, if_generation_match, timeout, retry):
        client: Any = self.bucket.client
        return client._http.create(self, size, content_type, if_generation_match)

    def download_as_bytes(self, *_args, **_kwargs) -> bytes:
        if not self.exists():
            raise NotFound(f'Local storage blob not found: {self.bucket.name}/{self.name}')
        self._check_generation(_kwargs.get('if_generation_match'))
        generation = self.generation
        data = self.path.read_bytes()
        self._check_generation(generation)
        return data

    def delete(self, *_args, **_kwargs) -> None:
        if not self.exists():
            raise NotFound(f'Local storage blob not found: {self.bucket.name}/{self.name}')
        self._check_generation(_kwargs.get('if_generation_match'))
        self.path.unlink()
        self._metadata_path.unlink(missing_ok=True)

    def open(self, mode: str = 'rb', *_args, **_kwargs):
        if mode not in {'rb', 'wb'}:
            raise ValueError(f'Unsupported local storage blob mode: {mode}')
        if 'w' in mode:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        elif not self.exists():
            raise NotFound(f'Local storage blob not found: {self.bucket.name}/{self.name}')
        return self.path.open(mode)

    def generate_signed_url(self, *_args, **_kwargs) -> str:
        base_url = os.environ.get(LOCAL_STORAGE_BASE_URL_ENV, '').strip().rstrip('/')
        if not base_url:
            raise RuntimeError(f'{LOCAL_STORAGE_BASE_URL_ENV} is required for local storage URLs')
        bucket = quote(self.bucket.name, safe='')
        name = quote(self.name, safe='/')
        return f'{base_url}/{bucket}/{name}'

    def make_public(self, *_args, **_kwargs) -> None:
        return None

    def patch(self, *_args, **_kwargs) -> None:
        self._metadata_path.parent.mkdir(parents=True, exist_ok=True)
        self._metadata_path.write_text(json.dumps(self.metadata))


class LocalBucket:
    def __init__(self, root: Path, name: str, client=None):
        self.client = client if client is not None else LocalStorageClient(root)
        self.root = root
        self.name = _safe_relative_path(name, label='bucket name').as_posix()
        if '/' in self.name:
            raise ValueError(f'Unsafe local storage bucket name: {name!r}')
        self.path.mkdir(parents=True, exist_ok=True)

    @property
    def path(self) -> Path:
        return self.root / self.name

    def blob(self, name: str, generation: int | None = None) -> LocalBlob:
        return LocalBlob(self, name, generation)

    def list_blobs(self, prefix: str = '', *_args, **_kwargs) -> Iterable[LocalBlob]:
        if prefix:
            _safe_relative_path(prefix.rstrip('/'), label='blob prefix')
        if not self.path.exists():
            return []
        blobs = [
            LocalBlob(self, path.relative_to(self.path).as_posix())
            for path in sorted(self.path.rglob('*'))
            if path.is_file() and path.relative_to(self.path).as_posix().startswith(prefix)
        ]
        for blob in blobs:
            blob.reload()
        return blobs

    def get_blob(self, name: str, *_args, **_kwargs) -> LocalBlob | None:
        blob = self.blob(name)
        return blob if blob.exists() else None

    def copy_blob(
        self,
        blob: LocalBlob,
        destination_bucket: 'LocalBucket',
        new_name: str,
        *_args,
        if_generation_match: int | None = None,
        **_kwargs,
    ) -> LocalBlob:
        destination = destination_bucket.blob(new_name)
        # Model GCS's conditional copy, which the sync bridge relies on to stay
        # idempotent: generation 0 is create-only, any other value must match
        # the destination's current generation.
        if if_generation_match is not None:
            current = destination.generation
            if int(if_generation_match) == 0:
                if current is not None:
                    raise PreconditionFailed('local storage create-only object exists')
            elif current != int(if_generation_match):
                raise PreconditionFailed('local storage generation mismatch')
        destination.path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(blob.path, destination.path)
        return destination


@dataclass
class _LocalSessionResponse:
    status_code: int
    properties: dict | None = None

    def json(self):
        return self.properties or {}

    def close(self):
        pass


class _LocalSessionHTTP:
    """Disk-backed sessions survive client/worker loss. Lock cancel against finalize.

    Tests may install before_request/after_request hooks to stage remote races;
    production lake code uses exactly the same session transport contract.
    """

    def __init__(self, client):
        self.client = client
        self.before_request: Callable[..., None] | None = None
        self.after_request: Callable[..., None] | None = None

    def create(self, blob, size, content_type, match):
        sessions = self.client.root / '.sessions'
        sessions.mkdir(parents=True, exist_ok=True)
        token = uuid.uuid4().hex
        state = {
            'bucket': blob.bucket.name,
            'key': blob.name,
            'size': size,
            'content_type': content_type,
            'match': match,
            'metadata': blob.metadata,
            'http_status': 308,
        }
        with (sessions / token).open('x') as file:
            json.dump(state, file)
        return f'local-session://{token}'

    def request(self, method, uri, *, data=b'', headers=None, **kwargs):
        if self.before_request is not None:
            self.before_request(method, uri, data, headers)
        token = uri.removeprefix('local-session://')
        if (
            not uri.startswith('local-session://')
            or len(token) != 32
            or any(c not in '0123456789abcdef' for c in token)
        ):
            return _LocalSessionResponse(404)
        try:
            file = (self.client.root / '.sessions' / token).open('r+')
        except FileNotFoundError:
            return _LocalSessionResponse(404)
        properties = None
        with file:
            _lock_file(file)
            state = json.load(file)
            status = state['http_status']
            if method == 'DELETE':
                if status == 308:
                    state['http_status'] = status = 499
            elif method == 'PUT' and not str((headers or {}).get('Content-Range', '')).startswith('bytes */'):
                if status == 308:
                    expected = f"bytes 0-{state['size'] - 1}/{state['size']}"
                    # GCS accepts one whole-object PUT with or without its full range.
                    if len(data) != state['size'] or (headers or {}).get('Content-Range', expected) != expected:
                        status = 400
                    else:
                        blob = self.client.bucket(state['bucket']).blob(state['key'])
                        blob.metadata = state['metadata']
                        try:
                            blob.upload_from_string(
                                data,
                                content_type=state['content_type'],
                                if_generation_match=state['match'],
                                retry=None,
                                **kwargs,
                            )
                            properties = {
                                'generation': str(blob.generation),
                                'size': str(blob.size),
                                'metadata': blob.metadata,
                                'contentType': blob.content_type,
                            }
                            state['http_status'] = status = 200
                        except PreconditionFailed:
                            state['http_status'] = status = 412
                elif status == 200:
                    status = 400  # A finalized capability cannot create again.
            file.seek(0)
            json.dump(state if state['http_status'] == 308 else {'http_status': state['http_status']}, file)
            file.truncate()
        response = _LocalSessionResponse(status, properties)
        if self.after_request is not None:
            self.after_request(method, uri, data, headers, response)
        return response


class LocalStorageClient:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._http = _LocalSessionHTTP(self)

    @classmethod
    def from_env(cls) -> 'LocalStorageClient | None':
        root = local_storage_root_from_env()
        return cls(root) if root is not None else None

    def bucket(self, name: str) -> LocalBucket:
        return LocalBucket(self.root, name, self)

    def get_bucket(self, name: str) -> LocalBucket:
        return self.bucket(name)


def storage_client_project() -> str:
    """Project for a keyless GCS client: the customer-data pin, then the host project."""
    return (
        os.environ.get('OMI_CUSTOMER_DATA_PROJECT')
        or os.environ.get('GOOGLE_CLOUD_PROJECT')
        or os.environ.get('FIREBASE_PROJECT_ID')
        or ''
    ).strip()


def create_storage_client():
    local_client = LocalStorageClient.from_env()
    if local_client is not None:
        return local_client
    if os.environ.get('SERVICE_ACCOUNT_JSON'):
        service_account_info = json.loads(os.environ['SERVICE_ACCOUNT_JSON'])
        credentials = service_account.Credentials.from_service_account_info(service_account_info)  # type: ignore[reportUnknownMemberType]  # google.oauth2 partial stubs
        return _configure_storage_transport(storage.Client(credentials=credentials))
    project = storage_client_project()
    client = storage.Client(project=project) if project else storage.Client()
    return _configure_storage_transport(client)


def _configure_storage_transport(client):
    _size_http_pool(client)
    try:
        instrument_storage_session(client._http, private_archive_bucket())
    except Exception as error:
        logging.getLogger(__name__).warning(
            'event=private_sync_get_metrics outcome=unavailable exception_type=%s', type(error).__name__
        )
    return client


def gcs_http_pool_maxsize() -> int:
    """Connections per GCS host for one process's shared client (default 128).

    urllib3's default pool keeps 10 connections per host, while one process's
    storage executor runs 128 workers against the same client. The overflow
    opened and discarded a connection per call ("Connection pool is full"), which
    slowed pusher teardown drains past their bounds (2026-11-04 admission jam).
    """
    try:
        value = int(os.getenv('GCS_HTTP_POOL_MAXSIZE', '128'))
    except ValueError:
        return 128
    return max(10, min(value, 512))


def _size_http_pool(client):
    """Mount a pool sized to executor concurrency; keep the default on failure."""
    try:
        size = gcs_http_pool_maxsize()
        session = client._http  # AuthorizedSession, created once per client
        current = session.get_adapter('https://storage.googleapis.com/')
        adapter_class = type(current)
        # Only replace the plain default adapter (no `requests` import in utils);
        # a subclass such as google-auth's mTLS adapter carries client-certificate
        # state that must be kept.
        if (adapter_class.__module__, adapter_class.__name__) != ('requests.adapters', 'HTTPAdapter'):
            return client
        session.mount('https://', adapter_class(pool_connections=4, pool_maxsize=size))
    except Exception as error:  # an unsized pool is the previous behaviour, never a startup failure
        logging.getLogger(__name__).warning(
            'event=gcs_http_pool outcome=default exception_type=%s', type(error).__name__
        )
    return client


_signing_token_lock = threading.Lock()

# IAM ``signBlob`` accepts only a token carrying the cloud-platform (or iam)
# scope. The storage client's own credentials are scoped to the devstorage
# scopes, and the Cloud Run metadata server honours that request, so reusing
# the client's token fails with ACCESS_TOKEN_SCOPE_INSUFFICIENT (measured on
# Cloud Run 2026-09-24; every keyless signed URL failed). Signing therefore uses
# a cloud-platform-scoped copy of the same identity.
_IAM_SIGNING_SCOPES = ('https://www.googleapis.com/auth/cloud-platform',)
_signing_credentials_by_source: dict[int, tuple[Any, Any]] = {}


def _iam_signing_credentials(credentials: Any) -> Any:
    """The same identity as ``credentials`` with a scope IAM ``signBlob`` accepts."""
    from google.auth import credentials as google_auth_credentials

    if not isinstance(credentials, google_auth_credentials.Scoped):
        return credentials
    cached = _signing_credentials_by_source.get(id(credentials))
    if cached is not None and cached[0] is credentials:
        return cached[1]
    scoped = credentials.with_scopes(list(_IAM_SIGNING_SCOPES))
    _signing_credentials_by_source[id(credentials)] = (credentials, scoped)
    return scoped


def iam_signing_kwargs(client: Any) -> dict[str, str]:
    """Signer arguments that let ``Blob.generate_signed_url`` work on a keyless identity.

    A JSON key signs V4 URLs locally. An attached Cloud Run service account or a
    GKE Workload Identity holds only an access token, and ``generate_signed_url``
    raises unless it is handed ``service_account_email`` + ``access_token``, in
    which case it signs through IAM ``signBlob`` (the identity needs
    ``iam.serviceAccounts.signBlob`` on itself, and the token needs the
    cloud-platform scope, which the storage client's own token lacks). Returns
    ``{}`` whenever the credentials can already sign, or are not real Google
    credentials (local harness, test fakes), so the key path and fakes are
    unchanged.
    """
    credentials = getattr(client, '_credentials', None)
    from google.auth import credentials as google_auth_credentials

    if not isinstance(credentials, google_auth_credentials.Credentials):
        return {}
    if isinstance(credentials, google_auth_credentials.Signing):
        return {}
    from google.auth.transport import requests as google_auth_requests

    with _signing_token_lock:
        signing_credentials = _iam_signing_credentials(credentials)
        if not signing_credentials.valid:
            signing_credentials.refresh(google_auth_requests.Request())
        token = signing_credentials.token
    email = getattr(signing_credentials, 'service_account_email', None)
    if not token or not isinstance(email, str) or '@' not in email:
        return {}
    return {'service_account_email': email, 'access_token': token}


def local_public_url(bucket_name: str | None, blob_name: str) -> str | None:
    if not bucket_name:
        return None
    client = LocalStorageClient.from_env()
    return client.bucket(bucket_name).blob(blob_name).public_url if client is not None else None
