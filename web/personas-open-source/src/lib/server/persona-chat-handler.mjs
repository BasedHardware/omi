import {
  PersonaAuthenticationError,
  PersonaGatewayUnavailableError,
  requestPersonaChatStream,
  resolvePersonaIdentity,
} from './persona-chat-gateway.mjs';
import { buildPersonaSystemPrompt } from './persona-chat-prompt.mjs';

const MAX_TEXT_CHARS = 4000;
const MAX_HISTORY_MESSAGES = 8;
const RATE_LIMIT_WINDOW_MS = 60_000;
const RATE_LIMIT_MAX_REQUESTS = 30;

/** Per-process fixed window. */
export function createRateLimiter({ now = Date.now } = {}) {
  const limits = new Map();
  return (key) => {
    const time = now();
    if (limits.size > 1000) {
      for (const [entryKey, entry] of limits) {
        if (entry.resetAt <= time) limits.delete(entryKey);
      }
    }
    const current = limits.get(key);
    if (!current || current.resetAt <= time) {
      limits.set(key, { count: 1, resetAt: time + RATE_LIMIT_WINDOW_MS });
      return false;
    }
    current.count += 1;
    return current.count > RATE_LIMIT_MAX_REQUESTS;
  };
}

const clientIp = (req) =>
  req.headers.get('x-forwarded-for')?.split(',')[0].trim() ||
  req.headers.get('x-real-ip') ||
  'unknown';

export function createPersonaChatHandler({
  loadChatPrompt,
  isRateLimited = createRateLimiter(),
  requestStream = requestPersonaChatStream,
}) {
  return async function handlePersonaChat(req) {
    try {
      if (isRateLimited(clientIp(req))) {
        return Response.json({ message: 'Too many requests' }, { status: 429 });
      }

      const { message, botId, conversationHistory } = await req.json();

      if (
        typeof botId !== 'string' ||
        !botId ||
        typeof message !== 'string' ||
        !message.trim()
      ) {
        return Response.json({ message: 'Bad param' }, { status: 400 });
      }
      if (message.length > MAX_TEXT_CHARS) {
        return Response.json({ message: 'Message too long' }, { status: 413 });
      }

      let chatPrompt;
      try {
        chatPrompt = await loadChatPrompt(botId);
      } catch (error) {
        console.error('Error fetching bot data:', error);
      }
      if (!chatPrompt) {
        return Response.json({ message: 'Persona not found' }, { status: 404 });
      }

      const history = (Array.isArray(conversationHistory) ? conversationHistory : [])
        .filter(
          (msg) =>
            typeof msg === 'object' &&
            msg !== null &&
            typeof msg.sender === 'string' &&
            typeof msg.text === 'string',
        )
        .slice(-MAX_HISTORY_MESSAGES)
        .map((msg) => ({
          role: msg.sender === 'user' ? 'user' : 'assistant',
          content: msg.text.slice(0, MAX_TEXT_CHARS),
        }));

      const identity = await resolvePersonaIdentity(req.headers.get('authorization'));
      const gatewayResponse = await requestStream({
        identity,
        messages: [
          { role: 'system', content: buildPersonaSystemPrompt(chatPrompt) },
          ...history,
          { role: 'user', content: message },
        ],
      });

      return new Response(gatewayResponse.body, {
        headers: {
          'Content-Type': 'text/event-stream',
          'Cache-Control': 'no-cache',
          Connection: 'keep-alive',
        },
      });
    } catch (error) {
      if (error instanceof PersonaAuthenticationError) {
        return Response.json({ error: 'Invalid authentication' }, { status: 401 });
      }
      if (error instanceof PersonaGatewayUnavailableError) {
        return Response.json({ error: 'Chat temporarily unavailable' }, { status: 503 });
      }
      console.error('Persona chat request failed', {
        errorType: error instanceof Error ? error.name : 'unknown',
      });
      return Response.json({ error: 'Failed to get response' }, { status: 500 });
    }
  };
}
