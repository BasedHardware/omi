import { render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

vi.mock('@tschk/moonshine-next/dynamic', () => ({ default: () => () => null }));
vi.mock('three-spritetext', () => ({ default: class {} }));
vi.mock('@/lib/api', () => ({
  getKnowledgeGraph: vi.fn(async () => {
    throw new Error('Failed to load knowledge graph');
  }),
}));

import { KnowledgeGraph } from '../KnowledgeGraph';

it('does not call the graph empty when it failed to load', async () => {
  render(<KnowledgeGraph />);

  expect(await screen.findByText('Failed to load knowledge graph')).toBeVisible();
  expect(screen.queryByText('Knowledge graph is empty')).toBeNull();
});
