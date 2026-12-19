import { beforeEach, describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({
  createJob: vi.fn(),
}));

vi.mock("@/lib/services/gcp-billing", () => ({
  getGcpBillingClient: () => ({ createJob: state.createJob }),
}));

import {
  darkVendorBalance,
  fetchVendorBalanceHistory,
  FINOPS_VENDOR_BALANCE_QUERY,
  isVendorBalanceDark,
  VENDOR_BALANCE_DARK_REASON,
} from "../wall-finops";
import { bigQueryFailure } from "../wall-source-error";
import vendorBalanceQuery from "../vendor-balance-query.json";
import { vendorBalanceRequest } from "../vendor-balance-request.cjs";

const TABLES = [
  "omi_finops.vendor_balance_snapshot",
  "omi_finops.vendor_balance_spend_daily",
];
const FALLBACK = "Soniox measured STT unavailable (balance line dark)";

describe("vendor balance dark state: classifier", () => {
  it("marks a missing vendor-balance table as dark with a non-error reason", () => {
    const failure = bigQueryFailure(
      {
        code: 404,
        message:
          "Not found: Table based-hardware:omi_finops.vendor_balance_snapshot was not found",
      },
      TABLES,
      FALLBACK
    );
    expect(failure.message).toBe(
      "omi_finops.vendor_balance_snapshot not found (table not created yet)"
    );
    expect(isVendorBalanceDark(failure)).toBe(true);
  });

  it("keeps a grant denial on a vendor-balance table as an error", () => {
    const failure = bigQueryFailure(
      {
        code: 403,
        message:
          "Access Denied: Table based-hardware:omi_finops.vendor_balance_spend_daily: User does not have permission",
      },
      TABLES,
      FALLBACK
    );
    expect(failure.message).toContain("missing dataViewer grant");
    expect(isVendorBalanceDark(failure)).toBe(false);
  });

  it("keeps an unnamed or unrelated failure as an error", () => {
    const unnamed = bigQueryFailure(
      { code: 404, message: "Not found" },
      TABLES,
      FALLBACK
    );
    expect(isVendorBalanceDark(unnamed)).toBe(false);
    expect(unnamed.message).toBe(FALLBACK);

    const timeout = bigQueryFailure(
      { code: 500, message: "Job timed out" },
      TABLES,
      FALLBACK
    );
    expect(isVendorBalanceDark(timeout)).toBe(false);
  });

  it("returns an empty history carrying the dark reason", () => {
    const dark = darkVendorBalance();
    expect(dark.dark).toBe(VENDOR_BALANCE_DARK_REASON);
    expect(dark.dark).toBe("Soniox balance not tracked (org key off)");
    expect(dark.snapshots).toBe(0);
    expect(dark.spend).toEqual({});
    expect(dark.flags).toEqual({});
  });
});

describe("fetchVendorBalanceHistory", () => {
  beforeEach(() => {
    state.createJob.mockReset();
  });

  it("uses a 20 MiB cap for the default 62-day query with a 30-second timeout", async () => {
    state.createJob.mockResolvedValue([{ getQueryResults: async () => [[]] }]);

    await fetchVendorBalanceHistory("2026-11-08");

    expect(state.createJob).toHaveBeenCalledExactlyOnceWith({
      location: "US",
      configuration: {
        dryRun: false,
        jobTimeoutMs: "30000",
        query: {
          query: FINOPS_VENDOR_BALANCE_QUERY,
          useLegacySql: false,
          useQueryCache: true,
          maximumBytesBilled: "20971520",
          parameterMode: "NAMED",
          queryParameters: [
            {
              name: "today",
              parameterType: { type: "DATE" },
              parameterValue: { value: "2026-11-08" },
            },
            {
              name: "days",
              parameterType: { type: "INT64" },
              parameterValue: { value: "62" },
            },
          ],
        },
      },
    });
  });

  it("renders the serving request for qualification with only the cache disabled", async () => {
    state.createJob.mockResolvedValue([{ getQueryResults: async () => [[]] }]);
    const today = "2026-11-08";
    await fetchVendorBalanceHistory(today);
    const [serving] = state.createJob.mock.calls[0];
    const probe = vendorBalanceRequest(vendorBalanceQuery, today, {
      uncached: true,
    });
    expect(serving).toEqual({
      location: probe.location,
      configuration: {
        ...probe.configuration,
        query: { ...probe.configuration.query, useQueryCache: true },
      },
    });
  });

  it("resolves dark when the vendor-balance table does not exist yet", async () => {
    state.createJob.mockRejectedValue({
      code: 404,
      message:
        "Not found: Table based-hardware:omi_finops.vendor_balance_snapshot was not found",
    });
    await expect(fetchVendorBalanceHistory("2026-11-08")).resolves.toEqual({
      ...darkVendorBalance(),
      dark: "Soniox vendorBalance missing_table (maximumBytesBilled=20971520)",
    });
  });

  it("rejects on a grant denial, so the leg stays an error", async () => {
    state.createJob.mockRejectedValue({
      code: 403,
      message:
        "Access Denied: Table based-hardware:omi_finops.vendor_balance_spend_daily: User does not have permission",
    });
    await expect(fetchVendorBalanceHistory("2026-11-08")).rejects.toThrow(
      "Soniox vendorBalance access_denied (maximumBytesBilled=20971520)"
    );
  });

  it("rejects a billed-byte cap error once, without forwarding job details", async () => {
    const getQueryResults = vi.fn().mockRejectedValue({
      code: 400,
      errors: [
        {
          reason: "invalidQuery",
          message:
            "Query exceeded limit for bytes billed: 10485760. 20971520 or higher required. private detail",
        },
      ],
    });
    state.createJob.mockResolvedValue([{ getQueryResults }]);
    await expect(fetchVendorBalanceHistory("2026-11-08")).rejects.toMatchObject(
      {
        message:
          "Soniox vendorBalance billed_bytes_cap (maximumBytesBilled=20971520)",
      }
    );
    expect(state.createJob).toHaveBeenCalledTimes(1);
    expect(getQueryResults).toHaveBeenCalledTimes(1);
  });

  it("rejects on an unrelated failure, so the leg stays an error", async () => {
    state.createJob.mockRejectedValue({ code: 500, message: "Job timed out" });
    await expect(fetchVendorBalanceHistory("2026-11-08")).rejects.toThrow(
      "Soniox vendorBalance query_failed (maximumBytesBilled=20971520)"
    );
  });
});
