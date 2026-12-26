import { render, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { RecordingControls } from '../RecordingControls';

const props = {
  duration: 12,
  micLevel: 0,
  systemLevel: 0,
  audioMode: 'mic-only' as const,
  onPause: vi.fn(),
  onResume: vi.fn(),
  onStop: vi.fn(),
};

it('shows Reconnecting only while the connection is down', () => {
  const { rerender } = render(
    <RecordingControls {...props} state="recording" isReconnecting />,
  );
  expect(screen.getByRole('status')).toHaveTextContent('Reconnecting');
  expect(screen.getByText(/microphone is still on/)).toBeInTheDocument();
  rerender(<RecordingControls {...props} state="recording" />);
  expect(screen.getByRole('status')).toHaveTextContent('Recording');
  expect(screen.queryByText(/microphone is still on/)).not.toBeInTheDocument();
});
