import { notFound } from 'next/navigation';
import { cn } from '@/src/lib/utils';
import {
  REF_RE,
  STAGE_META,
  SUPPORT_EMAIL,
  daysSince,
  formatDate,
  getCaseStatus,
  safeEmail,
} from './case-status.mjs';

export default async function CaseStatusPage({
  params,
}: {
  params: Promise<{ ref: string }>;
}) {
  const { ref } = await params;

  if (!REF_RE.test(ref)) {
    notFound();
  }

  const result = await getCaseStatus(ref);

  if (result.kind === 'not_found') {
    return (
      <div className="flex min-h-screen items-center justify-center bg-zinc-950 p-6">
        <div className="w-full max-w-md text-center">
          <h1 className="mb-2 text-lg font-semibold text-white">Case Not Found</h1>
          <p className="mb-1 text-sm text-zinc-400">
            No case found for reference{' '}
            <span className="font-mono text-zinc-300">{ref}</span>
          </p>
          <p className="mt-4 text-xs text-zinc-500">
            If you believe this is an error, contact{' '}
            <a
              href={`mailto:${SUPPORT_EMAIL}`}
              className="text-purple-400 hover:text-purple-300"
            >
              {SUPPORT_EMAIL}
            </a>
          </p>
        </div>
      </div>
    );
  }

  if (result.kind === 'error') {
    return (
      <div className="flex min-h-screen items-center justify-center bg-zinc-950 p-6">
        <div className="w-full max-w-md text-center">
          <h1 className="mb-2 text-lg font-semibold text-white">Something Went Wrong</h1>
          <p className="mb-1 text-sm text-zinc-400">
            Unable to load case <span className="font-mono text-zinc-300">{ref}</span>{' '}
            right now.
          </p>
          <p className="mt-4 text-xs text-zinc-500">
            Please try again later or contact{' '}
            <a
              href={`mailto:${SUPPORT_EMAIL}`}
              className="text-purple-400 hover:text-purple-300"
            >
              {SUPPORT_EMAIL}
            </a>
          </p>
        </div>
      </div>
    );
  }

  const status = result.data;
  const email = safeEmail(status.support_email);
  const meta = STAGE_META[status.stage] ?? STAGE_META['none'];
  const updatedDays = daysSince(status.updated_at);

  return (
    <div className="flex min-h-screen items-center justify-center bg-zinc-950 p-6">
      <div className="w-full max-w-md space-y-5">
        <div className="text-center">
          <h1 className="text-lg font-semibold text-white">Case Status</h1>
          <p className="mt-1 font-mono text-xs text-zinc-500">{status.case_ref}</p>
        </div>

        <div
          className={cn(
            'rounded-2xl p-5',
            'bg-gradient-to-b from-white/[0.03] to-white/[0.01]',
            'shadow-[0_0_0_1px_rgba(255,255,255,0.04),0_2px_4px_rgba(0,0,0,0.1),0_8px_16px_rgba(0,0,0,0.1)]',
          )}
        >
          <div
            className={cn('mb-4 flex items-center gap-2.5 rounded-xl px-3 py-2', meta.bg)}
          >
            <div className={cn('h-2 w-2 rounded-full', meta.dot)} />
            <span className={cn('text-sm font-medium', meta.text)}>{meta.label}</span>
          </div>

          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <span className="text-xs text-zinc-500">Created</span>
              <span className="text-sm text-zinc-300">
                {formatDate(status.created_at)}
              </span>
            </div>
            <div className="h-px bg-zinc-800" />
            <div className="flex items-center justify-between">
              <span className="text-xs text-zinc-500">Last Updated</span>
              <span className="text-sm text-zinc-300">
                {formatDate(status.updated_at)}
              </span>
            </div>
          </div>

          {status.message && (
            <>
              <div className="my-3 h-px bg-zinc-800" />
              <p className="text-sm leading-relaxed text-zinc-400">{status.message}</p>
            </>
          )}
        </div>

        {updatedDays >= 3 && (
          <div className="rounded-xl bg-zinc-900/50 px-4 py-3">
            <p className="text-xs leading-relaxed text-zinc-400">
              This case hasn&apos;t been updated in {updatedDays} days. If you need
              assistance, please contact{' '}
              <a
                href={`mailto:${email}`}
                className="text-purple-400 hover:text-purple-300"
              >
                {email}
              </a>
            </p>
          </div>
        )}

        <p className="text-center text-xs text-zinc-600">
          Need help?{' '}
          <a
            href={`mailto:${email}`}
            className="text-purple-400/70 hover:text-purple-300"
          >
            {email}
          </a>
        </p>
      </div>
    </div>
  );
}
