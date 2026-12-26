"""REDIS_DB_TLS opts the plugins Redis client into verified TLS; unset keeps plain TCP.

Run with the pinned plugin dependencies: scripts/run-plugin-redis-tls-tests.sh.
"""

import datetime
import importlib
import ipaddress
import os
import socket
import ssl
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import redis
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import redis_tls  # noqa: E402

TLS_ENVS = ('REDIS_DB_TLS', 'REDIS_DB_TLS_CA_CERT', 'SSL_CERT_FILE', 'SSL_CERT_DIR')


def _self_signed(directory: Path, name: str) -> tuple[Path, Path]:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address('127.0.0.1'))]), False)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), True)
        .sign(key, hashes.SHA256())
    )
    cert_path, key_path = directory / f'{name}.pem', directory / f'{name}.key'
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    return cert_path, key_path


class _StubRedis:
    """Answers PING with PONG and everything else with OK, over TLS."""

    def __init__(self, context: ssl.SSLContext) -> None:
        self.context = context
        self.listener = socket.create_server(('127.0.0.1', 0))
        self.port = self.listener.getsockname()[1]
        self.commands: list[bytes] = []
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while True:
            try:
                conn, _ = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn: socket.socket) -> None:
        try:
            conn = self.context.wrap_socket(conn, server_side=True)
            stream = conn.makefile('rb')
            while header := stream.readline():
                args = [stream.read(int(stream.readline()[1:]) + 2)[:-2] for _ in range(int(header[1:]))]
                self.commands.append(args[0].upper())
                conn.sendall(b'+PONG\r\n' if args[0].upper() == b'PING' else b'+OK\r\n')
        except (OSError, ValueError, ssl.SSLError):
            pass
        finally:
            conn.close()


class RedisTLSTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name in TLS_ENVS:
            os.environ.pop(name, None)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dir = Path(directory.name)
        self.server_cert, server_key = _self_signed(self.dir, 'server')
        self.other_ca, _ = _self_signed(self.dir, 'other')
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(self.server_cert, server_key)
        self.stub = _StubRedis(context)
        self.addCleanup(self.stub.listener.close)

    def _client(self):
        return redis_tls.redis_client(host='127.0.0.1', port=self.stub.port, password='pw', socket_timeout=2)

    def test_off_values_keep_plain_redis(self):
        for value in (None, '', '  ', '0', 'false', 'FALSE', 'no', ' off '):
            if value is not None:
                os.environ['REDIS_DB_TLS'] = value
            os.environ['REDIS_DB_TLS_CA_CERT'] = '/never/read.pem'
            self.assertIsNone(redis_tls.tls_context(), value)
            with mock.patch.object(redis, 'Redis') as built:
                redis_tls.redis_client(host='h', port=1)
            built.assert_called_once_with(host='h', port=1)

    def test_unknown_values_refuse_instead_of_plain_tcp(self):
        for value in ('treu', 'tls', 'enable', '2', 'y'):
            os.environ['REDIS_DB_TLS'] = value
            with self.assertRaisesRegex(redis_tls.RedisTLSConfigError, 'REDIS_DB_TLS'):
                redis_tls.tls_context()
            with mock.patch.object(redis, 'Redis') as built, self.assertRaises(redis_tls.RedisTLSConfigError):
                redis_tls.redis_client(host='h', port=1)
            built.assert_not_called()

    def test_on_values_build_a_verified_context(self):
        for value in ('1', 'true', ' True ', 'yes', 'ON'):
            os.environ['REDIS_DB_TLS'] = value
            context = redis_tls.tls_context()
            self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
            self.assertTrue(context.check_hostname)
            self.assertEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)

    def test_unusable_ca_refuses(self):
        (self.dir / 'not.pem').write_text('not a certificate')
        os.environ['REDIS_DB_TLS'] = 'true'
        for ca in (
            str(self.dir / 'missing.pem'),
            str(self.dir / 'not.pem'),
            '-----BEGIN CERTIFICATE-----\nnot base64\n-----END CERTIFICATE-----',
        ):
            os.environ['REDIS_DB_TLS_CA_CERT'] = ca
            with self.assertRaisesRegex(redis_tls.RedisTLSConfigError, 'REDIS_DB_TLS_CA_CERT'):
                redis_tls.tls_context()

    def test_handshake_with_a_file_or_inline_pem(self):
        os.environ['REDIS_DB_TLS'] = 'true'
        pem = self.server_cert.read_text()
        for ca in (str(self.server_cert), pem, pem.strip().replace('\n', '\\n')):
            os.environ['REDIS_DB_TLS_CA_CERT'] = ca
            self.assertEqual(len(redis_tls.tls_context().get_ca_certs()), 1)
            self.assertIs(self._client().ping(), True)
        self.assertEqual(self.stub.commands.count(b'PING'), 3)

    def test_custom_ca_drops_system_roots(self):
        # The server's CA is a system root, as a public CA would be.
        os.environ['SSL_CERT_FILE'] = str(self.server_cert)
        os.environ['SSL_CERT_DIR'] = str(self.dir / 'no-system-dir')
        os.environ['REDIS_DB_TLS'] = 'true'
        self.assertIs(self._client().ping(), True)
        self.stub.commands.clear()
        for ca in (str(self.other_ca), self.other_ca.read_text()):
            os.environ['REDIS_DB_TLS_CA_CERT'] = ca
            with self.assertRaises(redis.ConnectionError):
                self._client().ping()
        self.assertEqual(self.stub.commands, [])

    def test_db_module_builds_its_client_through_redis_tls(self):
        os.environ.update({'REDIS_DB_HOST': '127.0.0.1', 'REDIS_DB_PORT': str(self.stub.port), 'REDIS_DB_TLS': 'yes'})
        os.environ['REDIS_DB_TLS_CA_CERT'] = self.server_cert.read_text()
        db = importlib.import_module('db')
        self.addCleanup(importlib.reload, db)
        db = importlib.reload(db)
        self.assertIs(db.r.ping(), True)
        os.environ['REDIS_DB_TLS'] = 'tls'
        with self.assertRaises(redis_tls.RedisTLSConfigError):
            importlib.reload(db)
        os.environ['REDIS_DB_TLS'] = 'false'


if __name__ == '__main__':
    unittest.main()
