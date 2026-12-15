// @vitest-environment node
import { randomUUID } from "node:crypto";
import { Firestore } from "firebase-admin/firestore";
import { expect, it, vi } from "vitest";
import { countFirestoreReads } from "../firebase/read-counter";
import {
  reservePayout,
  openClaims,
  PayoutConflict,
  payoutKey,
} from "../affiliate-payout-claims";

const { getDb } = vi.hoisted(() => ({ getDb: vi.fn() }));
vi.mock("@/lib/firebase/admin", () => ({ getDb }));

it("keeps an idempotency key stable across order changes", () => {
  expect(payoutKey(42, [99, 1])).toBe(payoutKey(42, [1, 99]));
  expect(payoutKey(42, [99, 1])).not.toBe(payoutKey(42, [99, 2]));
});

const host = process.env.FIRESTORE_EMULATOR_HOST;
it.skipIf(!host || !/^127\.0\.0\.1:\d+$/.test(host))(
  "fences racing operators, persists lost responses and commits only exact receipts",
  async () => {
    const projectId = "demo-aff-" + randomUUID().slice(0, 8);
    const clients = [0, 1].map(
      () => new Firestore({ projectId, host, ssl: false })
    );
    const [first, second] = clients.map((db) => countFirestoreReads(db));
    const batch = {
      affiliate_id: 42,
      amount_cents: 1512,
      transaction_ids: [11, 12],
      destination: "acct_demo",
      operator_uid: "admin_a",
    };
    try {
      getDb.mockReturnValueOnce(first).mockReturnValue(second);
      const attempts = await Promise.allSettled([
        reservePayout(batch),
        reservePayout({
          ...batch,
          operator_uid: "admin_b",
          transaction_ids: [12, 11],
        }),
      ]);
      expect(attempts.filter((r) => r.status === "fulfilled")).toHaveLength(1);
      const rejected = attempts.find((r) => r.status === "rejected");
      expect(rejected?.status === "rejected" && rejected.reason).toBeInstanceOf(
        PayoutConflict
      );
      const winner = attempts.find((r) => r.status === "fulfilled")!;
      if (winner.status !== "fulfilled") throw new Error("No winner");
      const receipt = winner.value;
      expect(await openClaims()).toMatchObject([
        { affiliate_id: 42, transfer_id: null },
      ]);
      await expect(
        reservePayout({ ...batch, transaction_ids: [13] })
      ).rejects.toBeInstanceOf(PayoutConflict);
      await receipt.recordTransfer("tr_one");
      expect(await openClaims()).toMatchObject([{ transfer_id: "tr_one" }]);
      await expect(receipt.complete("tr_wrong")).rejects.toBeInstanceOf(
        PayoutConflict
      );
      await receipt.complete("tr_one");
      expect(await openClaims()).toEqual([]);
      await expect(
        reservePayout({ ...batch, transaction_ids: [13, 12] })
      ).rejects.toBeInstanceOf(PayoutConflict);
      await expect(
        reservePayout({ ...batch, affiliate_id: 55 })
      ).rejects.toBeInstanceOf(PayoutConflict);
      const next = await reservePayout({ ...batch, transaction_ids: [13] });
      await expect(receipt.recordTransfer("tr_late")).rejects.toBeInstanceOf(
        PayoutConflict
      );
      await next.recordTransfer("tr_two");
      await next.complete("tr_two");
      expect(await openClaims()).toEqual([]);
    } finally {
      await Promise.all(clients.map((client) => client.terminate()));
    }
  },
  30000
);
