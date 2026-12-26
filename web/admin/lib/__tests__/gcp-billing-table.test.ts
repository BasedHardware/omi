import { afterEach, describe, expect, it, vi } from "vitest";

const bigQueryCtor = vi.fn();
vi.mock("@google-cloud/bigquery", () => ({
  BigQuery: vi.fn().mockImplementation((...args: unknown[]) => {
    bigQueryCtor(...args);
    return { query: vi.fn() };
  }),
}));

import { billingTable, fetchGcpBilling } from "../services/gcp-billing";

describe("GCP billing table configuration", () => {
  const previous = process.env.GCP_BILLING_TABLE;
  afterEach(() => {
    if (previous === undefined) delete process.env.GCP_BILLING_TABLE;
    else process.env.GCP_BILLING_TABLE = previous;
    bigQueryCtor.mockClear();
  });

  it.each([undefined, "", "   "])(
    "returns null without a BigQuery client when GCP_BILLING_TABLE is %j",
    async (value) => {
      if (value === undefined) delete process.env.GCP_BILLING_TABLE;
      else process.env.GCP_BILLING_TABLE = value;
      vi.spyOn(console, "error").mockImplementation(() => {});
      expect(billingTable()).toBe("");
      await expect(fetchGcpBilling(7)).resolves.toBeNull();
      expect(bigQueryCtor).not.toHaveBeenCalled();
    }
  );

  it("trims a configured table", () => {
    process.env.GCP_BILLING_TABLE = "  example.ds.export_v1  ";
    expect(billingTable()).toBe("example.ds.export_v1");
  });
});
