import { X509Certificate } from 'node:crypto';
import { readFileSync } from 'node:fs';

const TLS_ON = new Set(['1', 'true', 'yes', 'on']);
const TLS_OFF = new Set(['', '0', 'false', 'no', 'off']);
const PEM_BLOCK = /-----BEGIN CERTIFICATE-----[\s\S]*?-----END CERTIFICATE-----/g;

/** On (1, true, yes, on) or off (unset, blank, 0, false, no, off), any case. Anything else throws. */
export function redisTlsFlag(env, name) {
  const value = (env[name] ?? '').trim().toLowerCase();
  if (TLS_ON.has(value)) return true;
  if (TLS_OFF.has(value)) return false;
  throw new Error(
    `${name} must be 1/true/yes/on or 0/false/no/off, got ${JSON.stringify(value)}`,
  );
}

/**
 * The CA bundle named by env[name]: an inline PEM (literal or escaped newlines) or a file
 * path. Unset or blank returns undefined. An unreadable file or a bad PEM throws.
 */
export function readRedisCa(env, name, readFile = readFileSync) {
  const value = env[name]?.trim();
  if (!value) return undefined;
  let pem;
  if (value.includes('-----BEGIN CERTIFICATE-----')) {
    pem = value.includes('\n') ? value : value.replaceAll('\\n', '\n');
  } else {
    try {
      pem = String(readFile(value, 'utf8'));
    } catch (error) {
      throw new Error(`${name}: cannot read the CA file: ${error.message}`);
    }
  }
  const blocks = pem.match(PEM_BLOCK) ?? [];
  try {
    if (blocks.length === 0) throw new Error('no PEM certificate');
    if (pem.replace(PEM_BLOCK, '').trim() !== '') {
      throw new Error('trailing or truncated PEM data');
    }
    for (const block of blocks) new X509Certificate(block);
  } catch (error) {
    throw new Error(`${name} is not a PEM certificate: ${error.message}`);
  }
  return pem;
}

/**
 * createClient options from the REDIS_DB_* env. REDIS_DB_TLS on switches to verified
 * TLS 1.2+ (rediss://); off keeps plain redis://; any other value throws.
 * REDIS_DB_TLS_CA_CERT (inline PEM or file path) replaces Node's default roots.
 *
 * @param {Record<string, string | undefined>} [env]
 * @param {typeof readFileSync} [readFile]
 * @returns {{
 *   url: string;
 *   username: string | undefined;
 *   password: string | undefined;
 *   socket?: { tls: true; minVersion: 'TLSv1.2'; rejectUnauthorized: true; ca?: string };
 * }}
 */
export function buildRedisClientOptions(env = process.env, readFile = readFileSync) {
  const tls = redisTlsFlag(env, 'REDIS_DB_TLS');
  const options = {
    url: `${tls ? 'rediss' : 'redis'}://${env.REDIS_DB_HOST}:${
      env.REDIS_DB_PORT || 6379
    }`,
    // Named ACL user. Unset or blank keeps the password-only login.
    username: env.REDIS_DB_USERNAME?.trim() || undefined,
    password: env.REDIS_DB_PASSWORD,
  };
  if (!tls) return options;
  const ca = readRedisCa(env, 'REDIS_DB_TLS_CA_CERT', readFile);
  return {
    ...options,
    socket: {
      tls: true,
      minVersion: 'TLSv1.2',
      rejectUnauthorized: true,
      ...(ca ? { ca } : {}),
    },
  };
}
