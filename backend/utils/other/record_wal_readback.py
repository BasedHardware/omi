"""Read back the exact archived generation before issuing a WAL receipt."""

import base64
import hashlib

import google_crc32c

from utils import encryption


def verified_original(bucket, path, uid, entry, expected, protection, existing):
    blob = bucket.blob(path)
    blob.reload(timeout=10, retry=None)
    generation = int(blob.generation or 0)
    if generation <= 0 or not blob.size or not blob.crc32c:
        raise ValueError('original requires generation size and checksum')
    if existing is not None and (existing['generation'] != str(generation) or existing['stored_size'] != blob.size):
        raise ValueError('retained original changed')
    if any((blob.metadata or {}).get(key) != value for key, value in expected.items()):
        raise ValueError('original metadata conflict')
    stored = blob.download_as_bytes(if_generation_match=generation, timeout=10, retry=None)
    checksum = base64.b64encode(google_crc32c.value(stored).to_bytes(4, 'big')).decode()
    if len(stored) != int(blob.size) or checksum != blob.crc32c:
        raise ValueError('original stored checksum mismatch')
    plaintext = stored
    if protection == 'enhanced':
        plaintext, consumed = encryption.decrypt_audio_chunk(stored, uid)
        if consumed != len(stored):
            raise ValueError('original ciphertext framing mismatch')
    if len(plaintext) != entry['size'] or hashlib.sha256(plaintext).hexdigest() != entry['sha256']:
        raise ValueError('original plaintext identity mismatch')
    return {
        'file_id': entry['file_id'],
        'name': entry['name'],
        'size': len(plaintext),
        'sha256': entry['sha256'],
        'generation': str(generation),
        'stored_size': len(stored),
        'crc32c': checksum,
        'uri': f'gs://{bucket.name}/{path}#{generation}',
    }
