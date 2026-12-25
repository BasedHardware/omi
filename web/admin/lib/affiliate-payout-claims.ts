import { createHash, randomUUID } from "node:crypto";
import { getDb } from "@/lib/firebase/admin";

const COLLECTION = "affiliate_payout_claims";
const REVIEW_LIMIT = 100;

export interface PayoutHold {
  affiliate_id: number;
  amount_cents: number;
  transfer_id: string | null;
  opened_at: string;
}

interface Claim extends PayoutHold {
  owner: string;
  request_key: string;
  transaction_ids: number[];
  operator_uid: string;
  destination: string;
}

export class PayoutConflict extends Error {}

// The operator, request time, amount and payout window must not make
// the same underlying set of commissions appear to be a new payment.
export function payoutKey(affiliate: number, ids: number[]) {
  return (
    "affiliate_payout_" +
    createHash("sha256")
      .update(JSON.stringify([affiliate, [...ids].sort((a, b) => a - b)]))
      .digest("hex")
  );
}

export async function openClaims() {
  const snapshot = await getDb()
    .collection(COLLECTION)
    .where("open", "==", true)
    .limit(REVIEW_LIMIT + 1)
    .get();
  if (snapshot.size > REVIEW_LIMIT) throw new Error("Payout review backlog");
  return snapshot.docs.map((doc): PayoutHold => {
    const { affiliate_id, amount_cents, transfer_id, opened_at } = doc.data();
    if (
      doc.id !== "active-" + affiliate_id ||
      !Number.isSafeInteger(affiliate_id) ||
      !Number.isSafeInteger(amount_cents) ||
      typeof opened_at !== "string" ||
      (transfer_id !== null && typeof transfer_id !== "string")
    ) {
      throw new Error("Invalid payout claim");
    }
    return { affiliate_id, amount_cents, transfer_id, opened_at };
  });
}

// A reservation is all-or-nothing. The active row prevents another operator
// from submitting a different set for this affiliate while the outcome is
// uncertain. Permanent transaction markers protect overlapping stale feeds.
export async function reservePayout(
  input: Pick<
    Claim,
    | "affiliate_id"
    | "amount_cents"
    | "transaction_ids"
    | "operator_uid"
    | "destination"
  >
) {
  const db = getDb();
  const claims = db.collection(COLLECTION);
  const id = input.affiliate_id;
  const claim: Claim = {
    ...input,
    owner: randomUUID(),
    request_key: payoutKey(id, input.transaction_ids),
    transfer_id: null,
    opened_at: new Date().toISOString(),
  };
  const current = claims.doc("active-" + id);
  try {
    await db.runTransaction(async (tx) => {
      tx.create(current, { ...claim, open: true });
      for (const txId of input.transaction_ids) {
        tx.create(claims.doc("tx-" + txId), { request_key: claim.request_key });
      }
    });
  } catch (err) {
    if ((err as { code?: number })?.code === 6) {
      throw new PayoutConflict(
        "Existing payout or previously submitted transactions"
      );
    }
    throw err;
  }

  // Stripe and GoAffPro calls must stay OUTSIDE retriable Firestore callbacks.
  // A failed write or a lost response leaves the claim active. No timeout or
  // dashboard action may release a claim without matching provider evidence.
  async function advance(transferId: string, settled: boolean) {
    if (!transferId) throw new Error("Missing transfer receipt");
    await db.runTransaction(async (tx) => {
      const existing = (await tx.get(current)).data();
      if (
        existing?.owner !== claim.owner ||
        existing?.request_key !== claim.request_key ||
        existing?.transfer_id !== (settled ? transferId : null)
      ) {
        throw new PayoutConflict("Payout claim changed");
      }
      if (!settled) {
        tx.update(current, { transfer_id: transferId });
        return;
      }
      tx.create(claims.doc("receipt-" + claim.request_key), {
        ...claim,
        transfer_id: transferId,
        recorded_at: new Date().toISOString(),
      });
      tx.delete(current);
    });
  }
  return {
    key: claim.request_key,
    recordTransfer: (transferId: string) => advance(transferId, false),
    complete: (transferId: string) => advance(transferId, true),
  };
}
