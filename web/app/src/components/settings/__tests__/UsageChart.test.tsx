import { afterEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import { UsageChart } from '../SettingsPage';

const history = [
  {
    date: '2027-01-02T04:00:00Z',
    transcription_seconds: 600,
    words_transcribed: 900,
    insights_gained: 1,
    memories_created: 2,
  },
];

describe('UsageChart', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it.each([
    ['UTC', '4:00'],
    ['America/New_York', '23:00'],
    ['Asia/Kolkata', '9:30'],
  ])("labels today's hours in %s local time", (timezone, label) => {
    vi.stubEnv('TZ', timezone);
    render(<UsageChart history={history} period="today" />);
    expect(screen.getByText(label)).toBeTruthy();
  });
});
