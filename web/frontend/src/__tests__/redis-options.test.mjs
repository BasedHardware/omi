import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import tls from 'node:tls';
import { after, before, describe, it } from 'node:test';

import { createClient } from 'redis';

import { buildRedisClientOptions } from '../lib/redis-options.mjs';

const BASE = {
  REDIS_DB_HOST: 'redis.internal',
  REDIS_DB_PORT: '13151',
  REDIS_DB_PASSWORD: 'synthetic',
};
const VERIFIED = { tls: true, minVersion: 'TLSv1.2', rejectUnauthorized: true };
const noRead = () => assert.fail('CA file read while TLS is off');

let dir;
let server;
let other;

// A self-signed CA certificate for 127.0.0.1, from the openssl CLI.
function selfSigned(name) {
  const key = join(dir, `${name}.key`);
  const cert = join(dir, `${name}.pem`);
  execFileSync(
    'openssl',
    [
      'req',
      '-x509',
      '-newkey',
      'ec',
      '-pkeyopt',
      'ec_paramgen_curve:prime256v1',
      '-nodes',
      '-keyout',
      key,
      '-out',
      cert,
      '-days',
      '1',
      '-subj',
      `/CN=${name}`,
      '-addext',
      'subjectAltName=IP:127.0.0.1',
      '-addext',
      'basicConstraints=critical,CA:TRUE',
    ],
    { stdio: 'ignore' },
  );
  return { key: readFileSync(key, 'utf8'), cert: readFileSync(cert, 'utf8'), path: cert };
}

// Answers PING with PONG and every other command with OK, over TLS.
async function startStub() {
  const commands = [];
  const versions = [];
  const stub = tls.createServer({ key: server.key, cert: server.cert }, (socket) => {
    versions.push(socket.getProtocol());
    let buffer = '';
    socket.on('error', () => {});
    socket.on('data', (chunk) => {
      buffer += chunk.toString('utf8');
      for (;;) {
        const parsed = parseCommand(buffer);
        if (!parsed) return;
        buffer = buffer.slice(parsed.length);
        commands.push(parsed.name);
        socket.write(parsed.name === 'PING' ? '+PONG\r\n' : '+OK\r\n');
      }
    });
  });
  stub.on('tlsClientError', () => {});
  await new Promise((resolve) => stub.listen(0, '127.0.0.1', resolve));
  return { port: stub.address().port, commands, versions, close: () => stub.close() };
}

function parseCommand(buffer) {
  const lines = buffer.split('\r\n');
  if (lines.length < 2 || !lines[0].startsWith('*')) return null;
  const count = Number(lines[0].slice(1));
  if (lines.length < 2 + count * 2) return null;
  let length = lines[0].length + 2;
  for (let i = 0; i < count; i++)
    length += lines[1 + i * 2].length + lines[2 + i * 2].length + 4;
  return { name: lines[2].toUpperCase(), length };
}

async function ping(env) {
  const options = buildRedisClientOptions(env);
  const client = createClient({
    ...options,
    socket: { ...options.socket, reconnectStrategy: false },
  });
  client.on('error', () => {});
  try {
    await client.connect();
    return await client.ping();
  } finally {
    if (client.isOpen) await client.disconnect();
  }
}

describe('buildRedisClientOptions', () => {
  before(() => {
    dir = mkdtempSync(join(tmpdir(), 'redis-tls-'));
    server = selfSigned('server');
    other = selfSigned('other');
  });
  after(() => rmSync(dir, { recursive: true, force: true }));

  for (const value of [undefined, '', '  ', 'false', 'FALSE', '0', 'no', ' off ']) {
    it(`keeps plain redis:// when REDIS_DB_TLS=${JSON.stringify(value)}`, () => {
      const env = { ...BASE, REDIS_DB_TLS_CA_CERT: '/etc/redis/ca.pem' };
      if (value !== undefined) env.REDIS_DB_TLS = value;
      assert.deepEqual(buildRedisClientOptions(env, noRead), {
        url: 'redis://redis.internal:13151',
        username: undefined,
        password: 'synthetic',
      });
    });
  }

  for (const value of ['treu', 'tls', 'enable', '2', 'y']) {
    it(`refuses REDIS_DB_TLS=${JSON.stringify(value)} instead of plain redis://`, () => {
      assert.throws(
        () => buildRedisClientOptions({ ...BASE, REDIS_DB_TLS: value }, noRead),
        /REDIS_DB_TLS must be/,
      );
    });
  }

  it('defaults the port and passes a named user', () => {
    const options = buildRedisClientOptions(
      { REDIS_DB_HOST: 'h', REDIS_DB_USERNAME: ' omi-app ' },
      noRead,
    );
    assert.equal(options.url, 'redis://h:6379');
    assert.equal(options.username, 'omi-app');
  });

  for (const value of ['true', 'TRUE', ' True ', '1', 'yes', 'on']) {
    it(`uses verified rediss:// with system roots when REDIS_DB_TLS=${JSON.stringify(
      value,
    )}`, () => {
      assert.deepEqual(
        buildRedisClientOptions({ ...BASE, REDIS_DB_TLS: value }, noRead),
        {
          url: 'rediss://redis.internal:13151',
          username: undefined,
          password: 'synthetic',
          socket: VERIFIED,
        },
      );
    });
  }

  it('loads REDIS_DB_TLS_CA_CERT from a file or inline PEM', () => {
    const reads = [];
    const fromFile = buildRedisClientOptions(
      { ...BASE, REDIS_DB_TLS: 'true', REDIS_DB_TLS_CA_CERT: ` ${server.path} ` },
      (path, encoding) => {
        reads.push(path);
        return readFileSync(path, encoding);
      },
    );
    assert.deepEqual(reads, [server.path]);
    assert.deepEqual(fromFile.socket, { ...VERIFIED, ca: server.cert });
    const escaped = server.cert.trim().replaceAll('\n', '\\n');
    for (const ca of [server.cert, escaped]) {
      const inline = buildRedisClientOptions(
        { ...BASE, REDIS_DB_TLS: 'true', REDIS_DB_TLS_CA_CERT: ca },
        noRead,
      );
      assert.equal(inline.socket.ca.trim(), server.cert.trim());
    }
  });

  it('fails closed on an unreadable file or a bad PEM', () => {
    const notPem = join(dir, 'not.pem');
    writeFileSync(notPem, 'not a certificate');
    const partialInline = `${server.cert}\n-----BEGIN CERTIFICATE-----\ntruncated`;
    const partialFile = join(dir, 'partial.pem');
    writeFileSync(partialFile, partialInline);
    for (const ca of [
      join(dir, 'missing.pem'),
      notPem,
      '-----BEGIN CERTIFICATE-----\nnot base64\n-----END CERTIFICATE-----',
      partialInline,
      partialFile,
    ]) {
      assert.throws(
        () =>
          buildRedisClientOptions({
            ...BASE,
            REDIS_DB_TLS: 'true',
            REDIS_DB_TLS_CA_CERT: ca,
          }),
        /REDIS_DB_TLS_CA_CERT/,
      );
    }
  });

  it('completes a verified loopback handshake with a file or inline CA', async () => {
    const stub = await startStub();
    try {
      const env = {
        REDIS_DB_HOST: '127.0.0.1',
        REDIS_DB_PORT: String(stub.port),
        REDIS_DB_TLS: 'true',
      };
      for (const ca of [
        server.path,
        server.cert,
        server.cert.trim().replaceAll('\n', '\\n'),
      ]) {
        assert.equal(await ping({ ...env, REDIS_DB_TLS_CA_CERT: ca }), 'PONG');
      }
      assert.equal(stub.commands.filter((name) => name === 'PING').length, 3);
      assert.ok(stub.versions.every((v) => v === 'TLSv1.2' || v === 'TLSv1.3'));
    } finally {
      stub.close();
    }
  });

  it('refuses a server signed by another CA or unknown to the system roots', async () => {
    const stub = await startStub();
    try {
      const env = {
        REDIS_DB_HOST: '127.0.0.1',
        REDIS_DB_PORT: String(stub.port),
        REDIS_DB_TLS: 'true',
      };
      for (const ca of [other.path, other.cert, undefined]) {
        await assert.rejects(ping(ca ? { ...env, REDIS_DB_TLS_CA_CERT: ca } : env));
      }
      assert.deepEqual(stub.commands, []);
    } finally {
      stub.close();
    }
  });
});
