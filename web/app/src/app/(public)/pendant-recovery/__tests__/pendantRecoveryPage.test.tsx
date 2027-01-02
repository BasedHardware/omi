import { describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import robots from '@/app/robots';

vi.mock('@/moonshine/register-client-route', () => ({
  registerMoonshineRoute: () => {},
}));

import PendantRecoveryPage from '@/app/(public)/pendant-recovery/page';

describe('PendantRecoveryPage', () => {
  it('renders read-only banner and browser warning when Web Bluetooth is unavailable', () => {
    render(<PendantRecoveryPage />);
    expect(screen.getByText(/Strictly Read-Only/i)).toBeTruthy();
    expect(screen.getByText(/Omi Pendant Audio Recovery/i)).toBeTruthy();
    expect(screen.getByText(/Desktop Chrome or Edge required/i)).toBeTruthy();
    const connectBtn = screen.getByRole('button', {
      name: /Connect Pendant/i,
    }) as HTMLButtonElement;
    expect(connectBtn.disabled).toBe(true);
  });

  it('keeps /pendant-recovery excluded from robots indexing', () => {
    const policy = robots();
    expect(policy.rules[0].disallow).toContain('/pendant-recovery');
  });
});
