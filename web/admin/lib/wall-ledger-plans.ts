import type { LedgerHistory } from "./services/finops-ledger";
import { LEDGER_DAYS_PER_MONTH } from "./wall-ledger";

type PlanCost = { allIn: number; variable: number; mrr: number };

export function settledLedgerPlans(
  ledger: LedgerHistory | undefined,
  allInByDay: ReadonlyMap<string, number>
): Map<string, Map<string, PlanCost>> {
  const result = new Map<string, Map<string, PlanCost>>();
  if (!ledger?.plans || !ledger.planSegments) return result;

  for (const day of ledger.margin) {
    if (
      !day.currentBasis ||
      !day.complete ||
      !allInByDay.has(day.day) ||
      day.variableCents == null ||
      day.allInCents == null
    )
      continue;
    const segments = ledger.planSegments.filter((s) => s.day === day.day);
    const costs = ledger.plans.filter((p) => p.day === day.day);
    if (
      !segments.length ||
      costs.length !== 2 * segments.length ||
      new Set(costs.map((p) => p.runId)).size !== 1
    )
      continue;

    const plans = new Map<string, PlanCost>();
    for (const { segment, mrrUsd } of segments) {
      const allIn = costs.filter(
        (p) => p.segment === segment && p.component === "ledger_all_in_total"
      );
      const variable = costs.filter(
        (p) => p.segment === segment && p.component === "ledger_variable_total"
      );
      if (allIn.length !== 1 || variable.length !== 1) break;
      plans.set(segment, {
        allIn: Math.round(allIn[0].usd * 100),
        variable: Math.round(variable[0].usd * 100),
        mrr: mrrUsd,
      });
    }
    // The producer always writes unattributed for residuals. System is optional
    // and gets its own cost rows on days with uid-less usage.
    if (plans.size !== segments.length || !plans.has("unattributed")) continue;
    const values = Array.from(plans.values());
    if (
      values.reduce((sum, p) => sum + p.allIn, 0) !== day.allInCents ||
      values.reduce((sum, p) => sum + p.variable, 0) !== day.variableCents
    )
      continue;
    result.set(day.day, plans);
  }
  return result;
}

export function planRevenue(mrr: number): number {
  return mrr / LEDGER_DAYS_PER_MONTH;
}
