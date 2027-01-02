import { getDoc, doc } from 'firebase/firestore';
import { db } from '@/lib/firebase';
import { createPersonaChatHandler } from '@/lib/server/persona-chat-handler.mjs';

export const POST = createPersonaChatHandler({
  loadChatPrompt: async (botId: string) => {
    const bot = (await getDoc(doc(db, 'plugins_data', botId))).data();
    return bot?.chat_prompt ?? bot?.persona_prompt;
  },
});
