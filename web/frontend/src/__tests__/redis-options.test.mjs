import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { buildRedisClientOptions } from '../lib/redis-options.mjs';

const BASE = {
  REDIS_DB_HOST: 'redis.internal',
  REDIS_DB_PORT: '13151',
  REDIS_DB_PASSWORD: 'synthetic',
};
const noRead = () => assert.fail('CA file read while TLS is off');

describe('buildRedisClientOptions', () => {
  for (const value of [undefined, '', '  ', 'false', '0', 'no', 'off']) {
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

  it('defaults the port and passes a named user', () => {
    const options = buildRedisClientOptions(
      { REDIS_DB_HOST: 'h', REDIS_DB_USERNAME: ' omi-app ' },
      noRead,
    );
    assert.equal(options.url, 'redis://h:6379');
    assert.equal(options.username, 'omi-app');
  });

  for (const value of ['true', 'TRUE', ' True ', '1', 'yes', 'on']) {
    it(`uses rediss:// with system roots when REDIS_DB_TLS=${JSON.stringify(
      value,
    )}`, () => {
      assert.deepEqual(
        buildRedisClientOptions({ ...BASE, REDIS_DB_TLS: value }, noRead),
        {
          url: 'rediss://redis.internal:13151',
          username: undefined,
          password: 'synthetic',
        },
      );
    });
  }

  it('loads REDIS_DB_TLS_CA_CERT into the TLS socket', () => {
    const reads = [];
    const options = buildRedisClientOptions(
      { ...BASE, REDIS_DB_TLS: 'true', REDIS_DB_TLS_CA_CERT: ' /etc/redis/ca.pem ' },
      (path) => {
        reads.push(path);
        return Buffer.from('PEM');
      },
    );
    assert.deepEqual(reads, ['/etc/redis/ca.pem']);
    assert.equal(options.url, 'rediss://redis.internal:13151');
    assert.deepEqual(options.socket, { tls: true, ca: Buffer.from('PEM') });
  });

  it('fails closed when the CA file cannot be read', () => {
    assert.throws(() =>
      buildRedisClientOptions({
        ...BASE,
        REDIS_DB_TLS: 'true',
        REDIS_DB_TLS_CA_CERT: '/missing/redis-ca.pem',
      }),
    );
  });
});
