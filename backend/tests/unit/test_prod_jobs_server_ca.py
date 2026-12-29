"""The prod-jobs Cloud SQL server CA ships in the backend image for erase recovery (SCA-3883)."""

import hashlib
import ssl
from pathlib import Path

CA = Path(__file__).resolve().parents[2] / 'certs' / 'prod-jobs-server-ca.pem'


def test_prod_jobs_server_ca_is_the_pinned_certificate():
    der = ssl.PEM_cert_to_DER_cert(CA.read_text())
    assert hashlib.sha256(der).hexdigest() == '083f540a5db7ab2d03373de2e6f29d0067c1338979c0ea232a7e0e9987773305'
