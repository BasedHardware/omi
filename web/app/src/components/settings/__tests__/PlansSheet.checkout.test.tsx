import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const capture = vi.hoisted(() =>
  vi.fn((_event: string, _properties?: Record<string, unknown>) => {
    throw new Error('localStorage blocked');
  }),
);

const createCheckoutSession = vi.fn(
  async (_priceId: string, _promotionCode?: string) => ({
    url: 'https://checkout.stripe.test/pay',
  }),
);
const upgradeSubscription = vi.fn();

vi.mock('posthog-js', () => ({
  default: {
    init: vi.fn(),
    capture,
    identify: vi.fn(),
    reset: vi.fn(),
    setPersonProperties: vi.fn(),
    get_property: vi.fn(),
  },
}));

vi.mock('@/lib/api', () => ({
  getAvailablePlans: vi.fn(),
  createCheckoutSession: (...args: [string, string?]) => createCheckoutSession(...args),
  upgradeSubscription: (priceId: string) => upgradeSubscription(priceId),
  cancelSubscription: vi.fn(),
  getCustomerPortal: vi.fn(),
  getUserSubscription: vi.fn(),
}));

import { PostHogManager } from '@/lib/analytics/posthog';
import { CHECKOUT_POPUP_BLOCKED } from '@/lib/checkoutWindow';
import { PlansSheet } from '@/components/settings/PlansSheet';

describe('PlansSheet checkout', () => {
  beforeEach(() => {
    PostHogManager.identify('user'); // events wait until auth has answered
    createCheckoutSession.mockClear();
    upgradeSubscription.mockClear();
    capture.mockClear();
    vi.stubGlobal(
      'open',
      vi.fn(() => ({} as Window)),
    );
  });

  afterEach(() => vi.unstubAllGlobals());

  it('starts checkout when analytics capture throws', async () => {
    render(
      <PlansSheet
        open
        onOpenChange={vi.fn()}
        onSubscriptionUpdate={vi.fn()}
        subscription={{ plan: 'basic', status: 'active', is_unlimited: false }}
        cachedPlans={[
          {
            id: 'price_plus_month',
            plan_id: 'plus',
            title: 'Plus Monthly',
            price_string: '$19',
            interval: 'month',
          },
        ]}
      />,
    );

    fireEvent.click(await screen.findByRole('button', { name: 'Continue to Payment' }));

    await waitFor(() => {
      expect(createCheckoutSession).toHaveBeenCalledWith('price_plus_month');
    });
    expect(screen.queryByText('An error occurred. Please try again.')).toBeNull();
    expect(window.open).toHaveBeenCalledWith(
      'https://checkout.stripe.test/pay',
      '_blank',
    );
  });

  it.each(['no URL', 'rejection'])(
    'records the selected plan before checkout creation ends in %s',
    async (failure) => {
      const selections = () =>
        capture.mock.calls.filter(([event]) => event === 'Upgrade Plan Selected');
      let selectionsBeforeRequest: ReturnType<typeof selections> = [];
      createCheckoutSession.mockImplementationOnce(async () => {
        selectionsBeforeRequest = selections();
        if (failure === 'rejection') throw new Error('checkout unavailable');
        return { url: '' };
      });
      render(
        <PlansSheet
          open
          onOpenChange={vi.fn()}
          onSubscriptionUpdate={vi.fn()}
          subscription={{ plan: 'basic', status: 'active', is_unlimited: false }}
          cachedPlans={[
            {
              id: 'price_plus_month',
              plan_id: 'plus',
              title: 'Plus Monthly',
              price_string: '$19',
              interval: 'month',
            },
          ]}
        />,
      );

      fireEvent.click(await screen.findByRole('button', { name: 'Continue to Payment' }));
      const message =
        failure === 'rejection'
          ? 'An error occurred. Please try again.'
          : 'Failed to create checkout session';
      expect(await screen.findByText(message)).toBeInTheDocument();
      expect(window.open).not.toHaveBeenCalled();
      expect(selectionsBeforeRequest).toEqual([
        [
          'Upgrade Plan Selected',
          { plan: 'plus', billing_interval: 'month', source: 'web_plans' },
        ],
      ]);
      expect(selections()).toHaveLength(1);
    },
  );

  it('renders a single-plan Omi Pro catalog as two intervals and checks out the selected one', async () => {
    // 2026-10-24 ruling: a new buyer's web catalog is unlimited_v2 only.
    // The sheet renders both billing intervals of the single tier, preselects
    // the first, checks out the selected price, and shows no other tier.
    render(
      <PlansSheet
        open
        onOpenChange={vi.fn()}
        onSubscriptionUpdate={vi.fn()}
        subscription={{ plan: 'basic', status: 'active', is_unlimited: false }}
        cachedPlans={[
          {
            id: 'price_omi_pro_month',
            plan_id: 'unlimited_v2',
            title: 'Unlimited Monthly',
            price_string: '$29.99/mo',
            interval: 'month',
          },
          {
            id: 'price_omi_pro_year',
            plan_id: 'unlimited_v2',
            title: 'Unlimited Annual',
            price_string: '$22.49/mo',
            interval: 'year',
          },
        ]}
      />,
    );

    expect(await screen.findByText('Unlimited Monthly')).toBeTruthy();
    expect(screen.getByText('Unlimited Annual')).toBeTruthy();
    expect(screen.queryByText('Plus Monthly')).toBeNull();

    fireEvent.change(screen.getByRole('textbox', { name: /Promotion code/ }), {
      target: { value: '  ANNUAL-GIFT  ' },
    });
    // Annual is selectable and becomes the checkout target.
    fireEvent.click(screen.getByRole('button', { name: /Unlimited Annual/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Continue to Payment' }));

    await waitFor(() => {
      expect(createCheckoutSession).toHaveBeenCalledWith(
        'price_omi_pro_year',
        'ANNUAL-GIFT',
      );
    });
    expect(window.open).toHaveBeenCalledWith(
      'https://checkout.stripe.test/pay',
      '_blank',
    );
  });
  it('keeps a blocked checkout retryable and only closes after a tab opens', async () => {
    const onOpenChange = vi.fn();
    const onSubscriptionUpdate = vi.fn();
    const open = vi.fn().mockReturnValueOnce(null).mockReturnValue({});
    vi.stubGlobal('open', open);
    render(
      <PlansSheet
        open
        onOpenChange={onOpenChange}
        onSubscriptionUpdate={onSubscriptionUpdate}
        subscription={{ plan: 'basic', status: 'active', is_unlimited: false }}
        cachedPlans={[
          {
            id: 'price_omi_pro_month',
            plan_id: 'unlimited_v2',
            title: 'Omi Pro Monthly',
            price_string: '$29.99/mo',
            interval: 'month',
          },
        ]}
      />,
    );
    fireEvent.click(await screen.findByRole('button', { name: 'Continue to Payment' }));
    expect(await screen.findByText(CHECKOUT_POPUP_BLOCKED)).toBeTruthy();
    expect(
      capture.mock.calls.filter(([event]) => event === 'Upgrade Plan Selected'),
    ).toEqual([
      [
        'Upgrade Plan Selected',
        {
          plan: 'unlimited_v2',
          billing_interval: 'month',
          source: 'web_plans',
        },
      ],
    ]);
    expect(capture.mock.calls.filter(([event]) => event === 'Checkout Opened')).toEqual(
      [],
    );
    expect(onOpenChange).not.toHaveBeenCalledWith(false);
    fireEvent.focus(window);
    expect(onSubscriptionUpdate).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Continue to Payment' }));
    await waitFor(() => expect(onOpenChange).toHaveBeenCalledWith(false));
    expect(capture.mock.calls.filter(([event]) => event === 'Checkout Opened')).toEqual([
      [
        'Checkout Opened',
        {
          plan: 'unlimited_v2',
          billing_interval: 'month',
          source: 'web_plans',
          provider: 'stripe',
        },
      ],
    ]);
    expect(createCheckoutSession).toHaveBeenCalledTimes(2);
    expect(createCheckoutSession).toHaveBeenLastCalledWith('price_omi_pro_month');
    expect(screen.queryByText(CHECKOUT_POPUP_BLOCKED)).toBeNull();
    fireEvent.focus(window);
    expect(onSubscriptionUpdate).toHaveBeenCalledTimes(1);
    expect(
      capture.mock.calls.filter(([event]) => event === 'Upgrade Plan Selected'),
    ).toEqual([
      [
        'Upgrade Plan Selected',
        {
          plan: 'unlimited_v2',
          billing_interval: 'month',
          source: 'web_plans',
        },
      ],
      [
        'Upgrade Plan Selected',
        {
          plan: 'unlimited_v2',
          billing_interval: 'month',
          source: 'web_plans',
        },
      ],
    ]);
  });

  it.each([
    ['backer grant (no stripe_subscription_id)', undefined],
    ['one-time org grant (pi_ id)', 'pi_org_grant_123'],
  ])(
    'starts Stripe Checkout instead of upgrade-subscription for active granted Plus (%s)',
    async (_label, stripeSubId) => {
      render(
        <PlansSheet
          open
          onOpenChange={vi.fn()}
          onSubscriptionUpdate={vi.fn()}
          subscription={{
            plan: 'plus',
            status: 'active',
            is_unlimited: true,
            stripe_subscription_id: stripeSubId,
            current_price_id: undefined,
            current_period_end: Math.floor(Date.UTC(2027, 3, 30, 19, 2, 54) / 1000),
          }}
          cachedPlans={[
            {
              id: 'price_omi_pro_month',
              plan_id: 'unlimited_v2',
              title: 'Omi Pro Monthly',
              price_string: '$29.99/mo',
              interval: 'month',
            },
          ]}
        />,
      );

      expect(await screen.findByText(/Active until April 30, 2027/)).toBeTruthy();
      expect(
        screen.queryByRole('button', { name: 'Manage Billing & Invoices' }),
      ).toBeNull();
      expect(screen.queryByRole('button', { name: 'Cancel Subscription' })).toBeNull();

      fireEvent.click(screen.getByRole('button', { name: 'Continue to Payment' }));

      await waitFor(() => {
        expect(createCheckoutSession).toHaveBeenCalledWith('price_omi_pro_month');
      });
      expect(upgradeSubscription).not.toHaveBeenCalled();
      expect(window.open).toHaveBeenCalledWith(
        'https://checkout.stripe.test/pay',
        '_blank',
      );
    },
  );
});
