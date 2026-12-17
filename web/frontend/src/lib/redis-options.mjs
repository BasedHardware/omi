import { readFileSync } from 'node:fs';

const TLS_ON = new Set(['1', 'true', 'yes', 'on']);

/**
 * createClient options from the REDIS_DB_* env. REDIS_DB_TLS (1, true, yes or on, any
 * case) switches to verified TLS; unset or anything else keeps plain redis://.
 * REDIS_DB_TLS_CA_CERT names a PEM bundle that replaces Node's default roots.
 */
export function buildRedisClientOptions(env = process.env, readFile = readFileSync) {
  const tls = TLS_ON.has((env.REDIS_DB_TLS ?? '').trim().toLowerCase());
  const options = {
    url: `${tls ? 'rediss' : 'redis'}://${env.REDIS_DB_HOST}:${
      env.REDIS_DB_PORT || 6379
    }`,
    // Named ACL user. Unset or blank keeps the password-only login.
    username: env.REDIS_DB_USERNAME?.trim() || undefined,
    password: env.REDIS_DB_PASSWORD,
  };
  const ca = tls ? env.REDIS_DB_TLS_CA_CERT?.trim() : '';
  return ca ? { ...options, socket: { tls: true, ca: readFile(ca) } } : options;
}
