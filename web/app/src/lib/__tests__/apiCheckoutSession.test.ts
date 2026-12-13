import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiHttpError, createCheckoutSession } from '@/lib/api';

vi.mock('@/lib/firebase', () => ({
  getIdToken: vi.fn().mockResolvedValue('test-token'),
}));
vi.mock('@/lib/clientDevice', () => ({
  getWebDeviceIdHash: vi.fn().mockResolvedValue('test-device'),
}));

describe('checkout-session refusals', () => {
  beforeEach(() => vi.restoreAllMocks());

  it('keeps the server detail and code of a 400', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const body = {
      detail: 'Use the code from your order email.',
      code: 'prepaid_year_unused',
    };
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify(body), { status: 400 }),
    );
    const error = await createCheckoutSession('price_plus_month').catch(
      (e: unknown) => e,
    );
    expect(error).toBeInstanceOf(ApiHttpError);
    expect(error).toMatchObject({ status: 400, ...body });
  });
});
