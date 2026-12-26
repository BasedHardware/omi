// Play a retained phone file on demand, apart from the live conversation timeline.
import { useEffect, useState } from 'react';
import { FileAudio } from 'lucide-react';
import { fetchAudioBlob } from '@/lib/api';

function Recording({ conversationId, id }: { conversationId: string; id: string }) {
  const [url, setUrl] = useState('');
  const [attempt, setAttempt] = useState(0);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (!attempt) return;
    const controller = new AbortController();
    const { signal } = controller;
    let current: string | undefined;
    fetchAudioBlob(conversationId, id, signal).then(
      (blobUrl) => {
        if (signal.aborted) URL.revokeObjectURL(blobUrl);
        else {
          current = blobUrl;
          setUrl(blobUrl);
        }
      },
      () => {
        if (!signal.aborted) setFailed(true);
      },
    );
    return () => {
      controller.abort();
      if (current) URL.revokeObjectURL(current);
    };
  }, [conversationId, id, attempt]);

  if (url && !failed) {
    return (
      <audio
        controls
        aria-label="Phone recording"
        className="w-full"
        src={url}
        onError={() => setFailed(true)}
      />
    );
  }
  const loading = attempt > 0 && !failed;
  return (
    <button
      type="button"
      disabled={loading}
      className="flex min-h-11 items-center gap-2 text-sm text-text-secondary hover:text-text-primary"
      onClick={() => {
        setUrl('');
        setFailed(false);
        setAttempt((n) => n + 1);
      }}
    >
      <FileAudio className="h-4 w-4" aria-hidden />
      {failed
        ? 'Couldn’t load phone recording. Try again'
        : loading
        ? 'Loading phone recording…'
        : 'Open phone recording'}
    </button>
  );
}

export function OriginalAudio({
  conversationId,
  ids,
}: {
  conversationId: string;
  ids: string[];
}) {
  const [selected, setSelected] = useState('');
  const id = ids.includes(selected) ? selected : ids[0];
  if (!id) return null;

  return (
    <div className="mb-4 rounded-xl border border-bg-quaternary bg-bg-tertiary px-3 py-1">
      {ids.length > 1 && (
        <select
          aria-label="Phone recording"
          className="my-1 w-full bg-transparent text-sm text-text-secondary"
          value={id}
          onChange={(event) => setSelected(event.target.value)}
        >
          {ids.map((value, index) => (
            <option key={value} value={value}>
              Phone recording {index + 1}
            </option>
          ))}
        </select>
      )}
      <Recording
        key={conversationId + '/' + id}
        conversationId={conversationId}
        id={id}
      />
    </div>
  );
}
