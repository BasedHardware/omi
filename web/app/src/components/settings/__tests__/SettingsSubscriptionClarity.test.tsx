import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';

const mocks = vi.hoisted(() => ({
  opened: vi.fn(),
  emptyPlans: false,

  selected: vi.fn(),
  succeeded: vi.fn(),
  checkout: vi.fn(async () => ({ url: 'https://checkout.stripe.test/pro' })),
  upgrade: vi.fn(async () => ({ status: 'success' })),
  cancel: vi.fn(async () => ({
    status: 'ok',
    message: 'Subscription scheduled for cancellation.',
  })),
  portal: vi.fn(async (): Promise<{ url: string } | null> => null),
  read: vi.fn(),
  subscription: {} as Record<string, unknown>,
}));
vi.mock('@tschk/moonshine-next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams('section=account'),
}));
vi.mock('@tschk/moonshine-next/link', () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));
vi.mock('@tschk/moonshine-next/image', () => ({
  default: (props: Record<string, unknown>) => <img {...props} alt="" />,
}));
vi.mock('@/components/auth/AuthProvider', () => ({
  useAuth: () => ({
    user: { uid: 'fixture', email: 'fixture@example.test', displayName: 'Fixture' },
    signOut: vi.fn(),
  }),
}));
vi.mock('@/lib/analytics/subscriptionFunnel', () => ({
  trackPaywallOpened: mocks.opened,
  trackCheckoutOpened: vi.fn(),
  trackUpgradePlanSelected: mocks.selected,
  trackUpgradeSucceeded: mocks.succeeded,
}));
vi.mock('@/lib/api', () => ({
  getUserLanguage: vi.fn(async () => 'en'),
  getCustomVocabulary: vi.fn(async () => []),
  getDailySummarySettings: vi.fn(async () => null),
  getAllUsageData: vi.fn(async () => null),
  getUserSubscription: mocks.read,
  getAvailablePlans: vi.fn(async () => {
    return {
      plans: mocks.emptyPlans
        ? []
        : [
            {
              id: 'price_plus',
              plan_id: 'plus',
              title: 'Plus Monthly',
              interval: 'month',
              price_string: '$17.99/mo',
              is_active: true,
            },
            {
              id: 'price_unlimited',
              plan_id: 'unlimited_v2',
              title: 'Unlimited Annual',
              interval: 'year',
              price_string: '$22.49/mo',
            },
          ],
    };
  }),
  createCheckoutSession: mocks.checkout,
  upgradeSubscription: mocks.upgrade,
  cancelSubscription: mocks.cancel,
  getCustomerPortal: mocks.portal,
}));
vi.mock('@/lib/planStorefrontGate', () => ({
  PlanStorefrontGate: { sheetEnabled: async () => false },
}));
import { SettingsPage, UsageSectionContent } from '../SettingsPage';

beforeEach(() => {
  vi.clearAllMocks();
  mocks.read.mockReset().mockImplementation(async () => mocks.subscription);
  mocks.emptyPlans = false;
  mocks.subscription = {
    plan: 'plus',
    status: 'active',
    is_unlimited: true,
    stripe_subscription_id: 'sub_plus',
    current_price_id: 'price_plus',
    transcription_seconds_limit: 90000,
    transcription_seconds_used: 45000,
  };
});

describe('Account billing keeps paid identity separate from the allowance', () => {
  it('shows Plus with its finite meter and records a real checkout selection', async () => {
    render(<SettingsPage />);
    expect(await screen.findByRole('heading', { name: 'Plus' })).toBeTruthy();
    expect(screen.getByText('12.5 h used of 25 h')).toBeTruthy();
    expect(screen.queryByText('Unlimited conversations')).toBeNull();
    // Finding the rendered heading does not await the paywall's passive effect.
    await waitFor(() =>
      expect(mocks.opened).toHaveBeenCalledExactlyOnceWith('usage_page', 'plus'),
    );
    fireEvent.click(screen.getByRole('button', { name: /Unlimited Annual/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Change Plan' }));
    await waitFor(() => expect(mocks.upgrade).toHaveBeenCalledWith('price_unlimited'));
    expect(mocks.selected).toHaveBeenCalledExactlyOnceWith(
      'unlimited_v2',
      'year',
      'usage_page',
    );
    await waitFor(() =>
      expect(mocks.succeeded).toHaveBeenCalledExactlyOnceWith('unlimited_v2', 'year'),
    );
  });

  it('does not record a paywall when prices load while usage is visible', async () => {
    const props: Parameters<typeof UsageSectionContent>[0] = {
      allUsage: null,
      subscription: { plan: 'plus', status: 'active' } as Parameters<
        typeof UsageSectionContent
      >[0]['subscription'],
      onSubscriptionUpdate: vi.fn(),
      cachedPlans: null,
    };
    const { rerender } = render(<UsageSectionContent {...props} />);
    fireEvent.click(screen.getByRole('button', { name: 'Usage' }));
    const plans = [
      {
        id: 'price_plus',
        plan_id: 'plus',
        title: 'Plus Monthly',
        interval: 'month',
        price_string: '$17.99/mo',
      },
    ] as Parameters<typeof UsageSectionContent>[0]['cachedPlans'];
    rerender(<UsageSectionContent {...props} cachedPlans={plans} />);
    expect(mocks.opened).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Plan' }));
    await waitFor(() =>
      expect(mocks.opened).toHaveBeenCalledExactlyOnceWith('usage_page', 'plus'),
    );
  });
  it('treats the cancel endpoint\'s "ok" answer as a recorded cancellation', async () => {
    const onSubscriptionUpdate = vi.fn();
    render(
      <UsageSectionContent
        allUsage={null}
        subscription={
          {
            plan: 'plus',
            status: 'active',
            is_unlimited: true,
            cancel_at_period_end: false,
            stripe_subscription_id: 'sub_plus',
            current_price_id: 'price_plus',
          } as Parameters<typeof UsageSectionContent>[0]['subscription']
        }
        onSubscriptionUpdate={onSubscriptionUpdate}
        cachedPlans={
          [
            {
              id: 'price_plus',
              plan_id: 'plus',
              title: 'Plus Monthly',
              interval: 'month',
              price_string: '$17.99/mo',
            },
          ] as Parameters<typeof UsageSectionContent>[0]['cachedPlans']
        }
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Plan' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel Subscription' }));
    // This page's confirm dialog is a plain panel: its button is the second of the name.
    expect(
      await screen.findByRole('heading', { name: 'Cancel Subscription?' }),
    ).toBeTruthy();
    fireEvent.click(
      screen.getAllByRole('button', { name: 'Cancel Subscription' }).at(-1)!,
    );
    await waitFor(() => expect(onSubscriptionUpdate).toHaveBeenCalled());
    expect(mocks.cancel).toHaveBeenCalledOnce();
    expect(screen.queryByText('Subscription scheduled for cancellation.')).toBeNull();
  });
  it('does not record a paywall when no pricing choices are available', async () => {
    mocks.emptyPlans = true;
    mocks.subscription = { plan: 'plus', status: 'active' };
    render(<SettingsPage />);
    await screen.findByRole('heading', { name: 'Plus' });
    expect(mocks.opened).not.toHaveBeenCalled();
  });

  it('records the Basic paywall impression only when plan choices become visible', async () => {
    mocks.subscription = {
      plan: 'basic',
      status: 'active',
      is_unlimited: false,
      transcription_seconds_limit: 18000,
      transcription_seconds_used: 3600,
    };
    render(<SettingsPage />);
    // Account section mounted, but the plan grid is still behind "See plans".
    expect(await screen.findByRole('button', { name: 'See plans' })).toBeTruthy();
    expect(mocks.opened).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'See plans' }));
    await waitFor(() =>
      expect(mocks.opened).toHaveBeenCalledExactlyOnceWith('usage_page', 'basic'),
    );
  });

  it('passes a legacy code to annual Checkout from the Basic plan grid', async () => {
    vi.stubGlobal(
      'open',
      vi.fn(() => ({} as Window)),
    );
    try {
      mocks.subscription = { plan: 'basic', status: 'active', is_unlimited: false };
      render(<SettingsPage />);
      fireEvent.click(await screen.findByRole('button', { name: 'See plans' }));
      // Let the grid's default plan selection effect settle before changing it.
      await waitFor(() =>
        expect(mocks.opened).toHaveBeenCalledExactlyOnceWith('usage_page', 'basic'),
      );
      fireEvent.click(await screen.findByRole('button', { name: /Unlimited Annual/ }));
      fireEvent.change(screen.getByRole('textbox', { name: /Promotion code/ }), {
        target: { value: 'ANNUAL-GIFT' },
      });
      fireEvent.click(screen.getByRole('button', { name: 'Continue to Payment' }));
      await waitFor(() =>
        expect(mocks.checkout).toHaveBeenCalledWith('price_unlimited', 'ANNUAL-GIFT'),
      );
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it('routes a non-Stripe granted Plus plan through checkout-session instead of upgrade-subscription', async () => {
    const openSpy = vi.fn(() => ({} as Window));
    vi.stubGlobal('open', openSpy);
    try {
      mocks.subscription = {
        plan: 'plus',
        status: 'active',
        is_unlimited: true,
        stripe_subscription_id: undefined,
        current_price_id: undefined,
        current_period_end: Math.floor(Date.UTC(2027, 3, 30, 19, 2, 54) / 1000),
        transcription_seconds_limit: 90000,
        transcription_seconds_used: 92820,
      };
      render(<SettingsPage />);
      expect(await screen.findByRole('heading', { name: 'Plus' })).toBeTruthy();
      expect(screen.getByText(/Active until Apr 30, 2027/)).toBeTruthy();
      expect(screen.queryByText(/Renews/)).toBeNull();
      expect(
        screen.queryByRole('button', { name: 'Manage Billing & Invoices' }),
      ).toBeNull();
      expect(screen.queryByRole('button', { name: 'Cancel Subscription' })).toBeNull();

      // The grid selects the server's current plan in an effect after the plans
      // fetch resolves; wait for that selection before choosing another plan.
      await screen.findByRole('button', { name: 'Current Plan' });
      fireEvent.click(screen.getByRole('button', { name: /Unlimited Annual/ }));
      fireEvent.click(await screen.findByRole('button', { name: 'Continue to Payment' }));
      await waitFor(() => expect(mocks.checkout).toHaveBeenCalledWith('price_unlimited'));
      expect(mocks.upgrade).not.toHaveBeenCalled();
      expect(openSpy).toHaveBeenCalledWith('https://checkout.stripe.test/pro', '_blank');
    } finally {
      vi.unstubAllGlobals();
    }
  });

  describe('after a plan that was ending is resumed', () => {
    const at = (month: number, day: number) =>
      Math.floor(Date.UTC(2027, month - 1, day, 12) / 1000);
    const ending = () => ({
      ...mocks.subscription,
      cancel_at_period_end: true,
      current_period_end: at(4, 30),
    });
    const RENEWS = 'Your Plus plan will renew on Apr 30, 2027.';

    // From here the plan cannot be read again unless the test says so.
    async function resume(answer: Record<string, unknown> = {}) {
      mocks.read.mockResolvedValueOnce(ending()).mockResolvedValue(null);
      mocks.checkout.mockResolvedValueOnce({
        status: 'reactivated',
        next_billing_date: at(4, 30),
        ...answer,
      } as never);
      render(<SettingsPage />);
      const button = await screen.findByRole('button', { name: 'Resubscribe' });
      await waitFor(() => expect(button).toBeEnabled());
      fireEvent.click(button);
      await screen.findByText(/will renew/);
    }

    async function cancel() {
      fireEvent.click(screen.getByRole('button', { name: 'Cancel Subscription' }));
      await screen.findByRole('heading', { name: 'Cancel Subscription?' });
      fireEvent.click(
        screen.getAllByRole('button', { name: 'Cancel Subscription' }).at(-1)!,
      );
    }

    afterEach(() => vi.unstubAllGlobals());

    it('does not offer to resume it again when the plan cannot be read', async () => {
      await resume();
      expect(screen.getByText(RENEWS)).toBeTruthy();
      expect(screen.queryByRole('button', { name: 'Resubscribe' })).toBeNull();
      expect(screen.getByRole('button', { name: 'Cancel Subscription' })).toBeTruthy();
    });

    it('names no renewal date the server did not give', async () => {
      await resume({ next_billing_date: undefined });
      expect(screen.getByText('Your plan will renew.')).toBeTruthy();
      expect(screen.queryByText(/2027/)).toBeNull();
    });

    it('keeps the confirmation when payment settings do not open', async () => {
      vi.stubGlobal('open', vi.fn().mockReturnValue(null));
      await resume();
      const manage = screen.getByRole('button', { name: 'Manage Billing & Invoices' });
      fireEvent.click(manage);
      expect(await screen.findByText('Failed to open payment portal')).toBeTruthy();
      expect(screen.getByText(RENEWS)).toBeTruthy();

      mocks.portal.mockResolvedValueOnce({ url: 'https://billing.test/portal' });
      fireEvent.click(manage);
      await waitFor(() => expect(window.open).toHaveBeenCalledOnce());
      expect(screen.getByText(RENEWS)).toBeTruthy();
    });

    describe('once Manage Billing has opened', () => {
      async function manageBilling() {
        await resume();
        mocks.portal.mockResolvedValueOnce({ url: 'https://billing.test/portal' });
        vi.stubGlobal('open', vi.fn().mockReturnValue({}));
        fireEvent.click(
          screen.getByRole('button', { name: 'Manage Billing & Invoices' }),
        );
        await waitFor(() => expect(window.open).toHaveBeenCalledOnce());
      }
      const comeBack = () => act(async () => void fireEvent.focus(window));

      it('keeps the confirmation until the plan is read again', async () => {
        await manageBilling();
        expect(screen.getByText(RENEWS)).toBeTruthy();
        await comeBack(); // the plan cannot be read
        expect(screen.getByText(RENEWS)).toBeTruthy();
      });

      it('replaces the confirmation with the newer answer', async () => {
        await manageBilling();
        expect(screen.getByText(RENEWS)).toBeTruthy();
        mocks.read.mockResolvedValue({
          ...mocks.subscription,
          current_period_end: at(12, 31),
        });
        await comeBack();
        expect(screen.getByText('Renews Dec 31, 2027')).toBeTruthy();
        expect(screen.queryByText(RENEWS)).toBeNull();
      });
    });

    it('says the plan ends when a newer read says so', async () => {
      await resume();
      mocks.portal.mockResolvedValueOnce({ url: 'https://billing.test/portal' });
      vi.stubGlobal('open', vi.fn().mockReturnValue(null));
      fireEvent.click(screen.getByRole('button', { name: 'Manage Billing & Invoices' }));
      await waitFor(() => expect(window.open).toHaveBeenCalledOnce());

      mocks.read.mockResolvedValue({ ...ending(), current_period_end: at(6, 15) });
      fireEvent.focus(window);
      expect(await screen.findByText('Your Plus plan ends Jun 15, 2027.')).toBeTruthy();
      expect(screen.queryByText(/will renew/)).toBeNull();
      expect(screen.getByRole('button', { name: 'Resubscribe' })).toBeTruthy();
    });

    it('gives the end date of a new cancel only once the server has said it', async () => {
      await resume();
      let answer!: (value: unknown) => void;
      mocks.read.mockReturnValueOnce(new Promise((resolve) => (answer = resolve)));
      await cancel();
      expect(await screen.findByText('Your Plus plan is set to end.')).toBeTruthy();
      expect(screen.queryByText(/2027/)).toBeNull();
      expect(screen.queryByText(/will renew/)).toBeNull();

      // A prepaid year ends later than the period this page knew about.
      await act(async () => answer({ ...ending(), current_period_end: at(12, 31) }));
      expect(screen.getByText('Your Plus plan ends Dec 31, 2027.')).toBeTruthy();
    });

    it('drops the failure of the first try once a cancel is recorded', async () => {
      mocks.cancel.mockRejectedValueOnce(new Error('offline'));
      await resume();
      await cancel();
      expect(await screen.findByText('Failed to cancel subscription')).toBeTruthy();
      fireEvent.click(
        screen.getAllByRole('button', { name: 'Cancel Subscription' }).at(-1)!,
      );
      expect(await screen.findByRole('button', { name: 'Resubscribe' })).toBeTruthy();
      expect(screen.queryByText('Failed to cancel subscription')).toBeNull();
    });

    it('drops the confirmation once the plan is changed', async () => {
      await resume();
      fireEvent.click(screen.getByRole('button', { name: /Unlimited Annual/ }));
      fireEvent.click(screen.getByRole('button', { name: 'Change Plan' }));
      await waitFor(() => expect(screen.queryByText(/will renew/)).toBeNull());
      expect(mocks.upgrade).toHaveBeenCalledWith('price_unlimited');
    });
  });
});
