import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

const read = (path) => readFileSync(new URL(`../../${path}`, import.meta.url), 'utf8');

test('the legal links and Flag for Removal lead somewhere', () => {
  const chat = read('app/chat/page.tsx');
  assert.match(chat, /<a\s+href=\{`mailto:[^>]*>\s*Flag for Removal/);
  for (const source of [
    chat,
    read('app/(auth)/login/page.tsx'),
    read('components/Footer.tsx'),
    read('components/shared/Footer.tsx'),
  ]) {
    assert.match(source, /pages\/terms-of-service"[^>]*>\s*Terms & Conditions/);
    assert.match(source, /pages\/privacy"[^>]*>(\s*<Button[^>]*>)?\s*Privacy Policy/);
  }
});

test('the home page does not load a list of personas it never shows', () => {
  assert.doesNotMatch(read('app/page.tsx'), /fetchChatbots|Failed to load chatbots/);
});
