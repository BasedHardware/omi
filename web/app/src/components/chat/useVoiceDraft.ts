import { useLayoutEffect, type RefObject } from 'react';
import { cacheSession } from '@/lib/cache';
import { readChatDraft, writeChatDraft } from './chatDraft';

// Navigation can remount the entire layout. Like the drafts, these belong to
// the tab, so returning to the same chat keeps pending dictation alive.
let thread = '';
let generation = 0;

export function setVoiceThread(appId: string | null, sessionId: string | null) {
  const next = JSON.stringify([appId, sessionId]);
  if (thread !== next) {
    thread = next;
    generation++;
  }
}

export function voiceSession() {
  const sameAccount = cacheSession();
  const started = generation;
  return () => sameAccount() && started === generation;
}

interface Composer {
  input: RefObject<HTMLInputElement | HTMLTextAreaElement | null>;
  setInput: (value: string) => void;
}

const composers = new Map<string, Composer>();

export function useVoiceDraft(
  key: string,
  input: Composer['input'],
  setInput: Composer['setInput'],
) {
  useLayoutEffect(() => {
    composers.set(key, { input, setInput });
    return () => {
      composers.delete(key);
    };
  }, [key, input, setInput]);

  return (words: string) => {
    const composer = composers.get(key);
    const field = composer?.input.current;
    const current = field?.value ?? readChatDraft(key);
    const value = current ? `${current} ${words}` : words;
    void writeChatDraft(key, value);
    composer?.setInput(value);
    field?.focus();
  };
}
