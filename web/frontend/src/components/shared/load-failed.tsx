'use client';

/**
 * The page could not be read right now, which is not the same as being gone or empty.
 * Next's `reset` only renders the failed answer again, so retrying loads the page.
 */
export default function LoadFailed({ title }: { title: string }) {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center gap-4 bg-black px-6 text-center text-white">
      <h1 className="text-2xl font-semibold">{title}</h1>
      <p className="text-gray-400">
        Something went wrong on our side. Try again in a moment.
      </p>
      <button
        type="button"
        className="rounded-full bg-white px-6 py-3 font-medium text-black"
        onClick={() => window.location.reload()}
      >
        Try again
      </button>
    </div>
  );
}
