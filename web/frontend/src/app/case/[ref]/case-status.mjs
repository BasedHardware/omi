const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL || 'https://api.omi.me';
export const SUPPORT_EMAIL = 'team@basedhardware.com';
const FETCH_TIMEOUT_MS = 10_000;

export const REF_RE = /^FU-[A-Fa-f0-9]{6,12}$/i;

/** @type {Record<string, { label: string; dot: string; text: string; bg: string }>} */
export const STAGE_META = {
  none: {
    label: 'Normal',
    dot: 'bg-green-400',
    text: 'text-green-400',
    bg: 'bg-green-500/[0.06]',
  },
  warning: {
    label: 'Warning',
    dot: 'bg-amber-400',
    text: 'text-amber-400',
    bg: 'bg-amber-500/[0.06]',
  },
  throttle: {
    label: 'Throttled',
    dot: 'bg-orange-400',
    text: 'text-orange-400',
    bg: 'bg-orange-500/[0.06]',
  },
  restrict: {
    label: 'Restricted',
    dot: 'bg-red-400',
    text: 'text-red-400',
    bg: 'bg-red-500/[0.06]',
  },
};

const EMAIL_RE = /^[a-zA-Z0-9.!#$&'*+/=^_`{|}~-]+@[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+$/;

/** @param {string} [raw] */
export function safeEmail(raw) {
  return raw && EMAIL_RE.test(raw) ? raw : SUPPORT_EMAIL;
}

/** @param {string} iso */
export function formatDate(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleDateString('en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

/** @param {string} iso */
export function daysSince(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return 0;
  return Math.floor((Date.now() - d.getTime()) / (1000 * 60 * 60 * 24));
}

/**
 * @typedef {{ case_ref: string, stage: 'none' | 'warning' | 'throttle' | 'restrict',
 *   message: string, created_at: string, updated_at: string, support_email?: string }} CaseStatus
 * @param {string} ref
 * @returns {Promise<{kind: 'ok', data: CaseStatus} | {kind: 'not_found'} | {kind: 'error'}>}
 */
export async function getCaseStatus(ref, fetchFn = fetch) {
  try {
    const res = await fetchFn(
      `${API_BASE_URL}/v1/fair-use/case/${encodeURIComponent(ref)}/status`,
      {
        cache: 'no-store',
        signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
      },
    );
    if (res.status === 404) return { kind: 'not_found' };
    if (!res.ok) return { kind: 'error' };
    return { kind: 'ok', data: await res.json() };
  } catch {
    return { kind: 'error' };
  }
}
