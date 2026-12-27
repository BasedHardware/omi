import { useLayoutEffect, type RefObject } from 'react';
import { readChatDraft, writeChatDraft } from './chatDraft';

interface Composer {
  input: RefObject<HTMLInputElement | HTMLTextAreaElement | null>;
  setInput: (value: string) => void;
}

// Navigation can remount the entire layout. Like the drafts, these belong to
// the tab, so dictated words follow the draft just as typed words do.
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
