import { act, fireEvent, render, renderHook, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { GoalDetailSheet } from '@/components/home/GoalDetailSheet';
import { useChat } from '@/hooks/useChat';
import { useGoalDetail } from '@/hooks/useGoalDetail';
import type { Goal } from '@/types/goals';

vi.mock('@/lib/firebase', () => ({ getIdToken: async () => 'token' }));
vi.mock('@/lib/clientDevice', () => ({ getWebDeviceIdHash: async () => null }));
vi.mock('@/lib/api', async (original) => ({
  ...(await original<typeof import('@/lib/api')>()),
  getGoalHistory: async () => [],
  getGoalAdvice: vi.fn(),
  sendMessageStream: vi.fn(),
}));
const { getGoalAdvice } = await import('@/lib/api');

it.each(['chat', 'advice', 'save'])(
  'ignores late answers after reopening %s',
  async (kind) => {
    let finish!: () => void;
    const pending = new Promise<void>((resolve) => {
      finish = resolve;
    });

    if (kind === 'chat') {
      const history = vi.fn(async () => {
        await pending;
        return Response.json([]);
      });
      vi.stubGlobal('fetch', history);
      const { result } = renderHook(() => useChat());
      await act(async () => {
        void result.current.loadHistory();
        void result.current.loadHistory();
        await result.current.sendMessage('New message');
        finish();
      });
      vi.unstubAllGlobals();
      expect.soft(history).toHaveBeenCalledTimes(1);
      expect(result.current.messages.map((m) => m.text)).toEqual(['New message']);
      expect(result.current.isLoading).toBe(false);
      return;
    }

    if (kind === 'advice') {
      vi.mocked(getGoalAdvice)
        .mockReturnValueOnce(pending.then(() => 'Old'))
        .mockResolvedValueOnce('New');
      const { result, rerender } = renderHook((id: string | null) => useGoalDetail(id), {
        initialProps: 'a' as string | null,
      });
      act(() => {
        void result.current.requestAdvice();
      });
      rerender(null);
      rerender('a');
      await act(() => result.current.requestAdvice());
      await act(async () => finish());
      expect(result.current.advice).toBe('New');
      return;
    }

    const onClose = vi.fn();
    const sheet = (id: string | null) => (
      <GoalDetailSheet
        goal={
          id ? ({ id, title: id, goal_type: 'boolean', target_value: 1 } as Goal) : null
        }
        onSave={() => pending.then(() => true)}
        onClose={onClose}
      />
    );
    const { rerender } = render(sheet('a'));
    const edit = (value: string) =>
      fireEvent.change(screen.getByLabelText('Title'), { target: { value } });
    edit('Edited A');
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    rerender(sheet(null));
    rerender(sheet('b'));
    edit('Edited B');
    await act(async () => finish());
    expect(onClose).not.toHaveBeenCalled();
    expect(screen.getByLabelText('Title')).toHaveValue('Edited B');
  },
);
