import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const cancelSubscription = vi.fn();
const getCancelNotice = vi.fn();

vi.mock('posthog-js', () => ({
  default: {
    init: vi.fn(),
    capture: vi.fn(),
    identify: vi.fn(),
    reset: vi.fn(),
    setPersonProperties: vi.fn(),
  },
}));

vi.mock('@/lib/api', () => ({
  getAvailablePlans: vi.fn(),
  createCheckoutSession: vi.fn(),
  upgradeSubscription: vi.fn(),
  cancelSubscription: (...args: unknown[]) => cancelSubscription(...args),
  getCancelNotice: () => getCancelNotice(),
  getCustomerPortal: vi.fn(),
  getUserSubscription: vi.fn(),
}));

import { PlansSheet } from '@/components/settings/PlansSheet';

const plans = [
  {
    id: 'price_plus_month',
    plan_id: 'plus',
    title: 'Plus Monthly',
    price_string: '$19.99/mo',
    interval: 'month',
  },
];

function renderSheet() {
  const onSubscriptionUpdate = vi.fn();
  const onOpenChange = vi.fn();
  render(
    <PlansSheet
      open
      onOpenChange={onOpenChange}
      onSubscriptionUpdate={onSubscriptionUpdate}
      subscription={{
        plan: 'plus',
        status: 'active',
        is_unlimited: true,
        cancel_at_period_end: false,
        stripe_subscription_id: 'sub_plus_month',
        current_price_id: 'price_plus_month',
        current_period_end: Math.floor(Date.UTC(2026, 11, 20) / 1000),
        features: [],
      }}
      cachedPlans={plans}
    />,
  );
  return { onSubscriptionUpdate, onOpenChange };
}

async function confirmCancel() {
  fireEvent.click(await screen.findByRole('button', { name: 'Cancel Subscription' }));
  await waitFor(() => expect(confirmButton().disabled).toBe(false));
  fireEvent.click(confirmButton());
}

function cancelDialog() {
  return within(screen.getByRole('dialog', { name: 'Cancel Subscription?' }));
}

function confirmButton() {
  return cancelDialog().getByRole<HTMLButtonElement>('button', {
    name: 'Cancel Subscription',
  });
}

describe('PlansSheet cancel', () => {
  beforeEach(() => {
    cancelSubscription.mockReset();
    getCancelNotice.mockReset().mockResolvedValue(null);
  });

  it('treats the server "ok" answer as a recorded cancellation', async () => {
    cancelSubscription.mockResolvedValue({
      status: 'ok',
      message: 'Subscription scheduled for cancellation.',
    });
    const { onSubscriptionUpdate, onOpenChange } = renderSheet();

    await confirmCancel();

    await waitFor(() => expect(onSubscriptionUpdate).toHaveBeenCalled());
    expect(onOpenChange).toHaveBeenCalledWith(false);
    expect(screen.queryByText('Subscription scheduled for cancellation.')).toBeNull();
    expect(screen.queryByText('Failed to cancel subscription')).toBeNull();
  });

  it.each([
    [null, /remain active until December (19|20), 2026/],
    ['A payment for this period has already started.', /already started/],
  ])('says what the server knows about the period (%s)', async (notice, text) => {
    getCancelNotice.mockResolvedValue(notice);
    renderSheet();
    expect(getCancelNotice).not.toHaveBeenCalled();

    fireEvent.click(await screen.findByRole('button', { name: 'Cancel Subscription' }));

    const dialog = await screen.findByRole('dialog', { name: 'Cancel Subscription?' });
    expect(await within(dialog).findByText(text)).toBeTruthy();
    expect(within(dialog).queryAllByText(/remain active/)).toHaveLength(notice ? 0 : 1);
  });

  it('promises no end date and waits until the server has answered', async () => {
    let answer: (notice: string | null) => void = () => {};
    getCancelNotice.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    renderSheet();
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel Subscription' }));

    expect(cancelDialog().getByText(/^Checking when/)).toBeTruthy();
    expect(cancelDialog().queryByText(/remain active/)).toBeNull();
    expect(confirmButton().disabled).toBe(true);

    answer(null);
    expect(await cancelDialog().findByText(/remain active/)).toBeTruthy();
    expect(confirmButton().disabled).toBe(false);
  });

  it.each(['fails', 'never answers'])(
    'still lets the owner cancel when the check %s',
    async (how) => {
      if (how === 'fails') getCancelNotice.mockRejectedValue(new Error('down'));
      else getCancelNotice.mockReturnValue(new Promise(() => {}));
      renderSheet();
      fireEvent.click(await screen.findByRole('button', { name: 'Cancel Subscription' }));

      const text = /couldn't check when your plan would end/;
      expect(
        await cancelDialog().findByText(text, undefined, { timeout: 7000 }),
      ).toBeTruthy();
      expect(cancelDialog().queryByText(/remain active/)).toBeNull();
      expect(confirmButton().disabled).toBe(false);
    },
    10000,
  );

  it("shows the server's refusal and keeps the plan", async () => {
    cancelSubscription.mockResolvedValue({
      status: 'error',
      message: 'This plan was prepaid with a code and has no renewal to cancel.',
    });
    const { onSubscriptionUpdate, onOpenChange } = renderSheet();

    await confirmCancel();

    expect(
      await screen.findByText(
        'This plan was prepaid with a code and has no renewal to cancel.',
      ),
    ).toBeTruthy();
    expect(onSubscriptionUpdate).not.toHaveBeenCalled();
    expect(onOpenChange).not.toHaveBeenCalledWith(false);
  });
});
