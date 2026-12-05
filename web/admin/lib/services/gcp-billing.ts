import { BigQuery } from "@google-cloud/bigquery";

// Daily net GCP spend from the BigQuery billing export.
//
// Method follows the cost-monitoring contract established in the
// gcp-cost-efficiency knowledge-base project:
//   - net = cost + credits (gross alone overstates; promo/committed-use
//     credits are real money not spent),
//   - filter on _PARTITIONTIME (ingestion partition) so queries don't scan
//     the whole table — a bare usage_start_time filter does,
//   - the export lags ~11h and back-fills for up to two days, so the series
//     ends at D-2; later days would silently under-report and hide ramps.
//
// Credentials: GCP_BILLING_SA_JSON (service-account JSON string) or ambient
// ADC. The Firebase admin SA is NOT assumed to have BigQuery access.

// The billing-export table is deployment configuration (GCP_BILLING_TABLE,
// set from the prod GitHub environment variable of the same name in
// .github/workflows/gcp_admin.yml). Without it the GCP spend series is
// unavailable rather than read from a hard-coded table.

// Services whose spend is LLM inference (split by the LLM usage mix rather
// than the general activity mix downstream).
const LLM_SERVICE_PATTERN = /vertex|gemini|generative/i;

export interface GcpDailyCost {
  date: string; // YYYY-MM-DD (UTC usage day)
  netUsd: number;
  grossUsd: number;
  llmNetUsd: number; // Vertex/Gemini portion of netUsd
  /** Net USD by GCP service for this day (one-time incident detection). */
  services?: Record<string, number>;
  /** The prepaid Vertex reserved-capacity SKU (Provisioned Throughput), net.
   * Already inside netUsd/llmNetUsd; carried separately so the variable-margin
   * tile can exclude it (David 2026-10-23) without a second billing read. */
  vertexReservedUsd?: number;
  /** Net USD on the development project (`DEV_PROJECT_ID`) for the day, all
   * services. Excluded from the variable margin (David 2026-11-02); the
   * all-in stack keeps counting it and names it on its own line. */
  devNetUsd?: number;
}

export interface GcpServiceCost {
  service: string;
  netUsd: number;
  isLlm: boolean;
}

export interface GcpBillingSnapshot {
  daily: GcpDailyCost[];
  services: GcpServiceCost[]; // totals over the same window
  windowStart: string;
  windowEnd: string; // inclusive; always D-2 or older
}

/** The development GCP project. Its spend is not production cost: the variable
 * margin excludes it and shows it on its own line. Override with
 * OMI_TV_DEV_PROJECT_ID; the default is the dev project in infrastructure/opentofu. */
export const DEV_PROJECT_ID =
  process.env.OMI_TV_DEV_PROJECT_ID || "based-hardware-dev";

let client: BigQuery | null = null;

export function getGcpBillingClient(): BigQuery | null {
  if (client) return client;
  const raw = process.env.GCP_BILLING_SA_JSON;
  try {
    if (raw) {
      const sa = JSON.parse(raw);
      client = new BigQuery({
        projectId: sa.project_id,
        credentials: {
          client_email: sa.client_email,
          private_key: sa.private_key,
        },
      });
    } else {
      client = new BigQuery(); // ADC (local dev / explicitly-granted runtime SA)
    }
    return client;
  } catch (err) {
    console.error("GCP billing client init failed:", err);
    return null;
  }
}

export function billingTable(): string {
  return (process.env.GCP_BILLING_TABLE || "").trim();
}

// Exported for tests.
export function isLlmService(service: string): boolean {
  return LLM_SERVICE_PATTERN.test(service);
}

export async function fetchGcpBilling(
  days: number
): Promise<GcpBillingSnapshot | null> {
  const table = billingTable();
  if (!table) {
    console.error("GCP billing unavailable: GCP_BILLING_TABLE is not set");
    return null;
  }
  const bq = getGcpBillingClient();
  if (!bq) return null;

  // Inclusive end at D-2; start so the series still spans `days` days. The
  // reserved-capacity column matches the FinOps component classifier's SKU
  // rule verbatim (backend/scripts/finops/gcp_component_classifier.sql), so
  // the two never drift on what "prepaid Vertex reserved" means.
  const query = `
    SELECT
      FORMAT_DATE('%F', DATE(usage_start_time)) AS day,
      service.description AS service,
      ROUND(SUM(cost) + SUM(IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) c), 0)), 2) AS net_usd,
      ROUND(SUM(cost), 2) AS gross_usd,
      ROUND(SUM(IF(sku.description LIKE 'Vertex AI: Provisioned Throughput%',
                  cost + IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) c), 0), 0)), 2) AS reserved_usd,
      ROUND(SUM(IF(project.id = @devProject,
                  cost + IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) c), 0), 0)), 2) AS dev_net_usd
    FROM \`${table}\`
    WHERE _PARTITIONTIME >= TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL @scanDays DAY)
      AND usage_start_time >= TIMESTAMP_SUB(TIMESTAMP_TRUNC(CURRENT_TIMESTAMP(), DAY), INTERVAL @windowDays DAY)
      AND usage_start_time < TIMESTAMP_SUB(TIMESTAMP_TRUNC(CURRENT_TIMESTAMP(), DAY), INTERVAL 1 DAY)
    GROUP BY day, service
  `;
  try {
    const [rows] = await bq.query({
      query,
      params: {
        scanDays: days + 7,
        windowDays: days + 1,
        devProject: DEV_PROJECT_ID,
      },
      location: "US",
    });

    const dailyMap = new Map<string, GcpDailyCost>();
    const serviceMap = new Map<string, GcpServiceCost>();
    for (const row of rows as {
      day: string;
      service: string;
      net_usd: number;
      gross_usd: number;
      reserved_usd: number | null;
      dev_net_usd: number | null;
    }[]) {
      const entry = dailyMap.get(row.day) ?? {
        date: row.day,
        netUsd: 0,
        grossUsd: 0,
        llmNetUsd: 0,
        vertexReservedUsd: 0,
        devNetUsd: 0,
      };
      entry.netUsd += row.net_usd;
      entry.services = entry.services ?? {};
      entry.services[row.service] =
        (entry.services[row.service] ?? 0) + row.net_usd;
      entry.grossUsd += row.gross_usd;
      entry.vertexReservedUsd =
        (entry.vertexReservedUsd ?? 0) + (row.reserved_usd ?? 0);
      entry.devNetUsd = (entry.devNetUsd ?? 0) + (row.dev_net_usd ?? 0);
      const llm = isLlmService(row.service);
      if (llm) entry.llmNetUsd += row.net_usd;
      dailyMap.set(row.day, entry);

      const svc = serviceMap.get(row.service) ?? {
        service: row.service,
        netUsd: 0,
        isLlm: llm,
      };
      svc.netUsd += row.net_usd;
      serviceMap.set(row.service, svc);
    }
    const daily = Array.from(dailyMap.values()).sort((a, b) =>
      a.date.localeCompare(b.date)
    );
    if (daily.length === 0) return null;
    const round = (v: number) => Math.round(v * 100) / 100;
    for (const d of daily) {
      d.netUsd = round(d.netUsd);
      d.grossUsd = round(d.grossUsd);
      d.llmNetUsd = round(d.llmNetUsd);
      d.vertexReservedUsd = round(d.vertexReservedUsd ?? 0);
      d.devNetUsd = round(d.devNetUsd ?? 0);
    }
    const services = Array.from(serviceMap.values())
      .map((s) => ({ ...s, netUsd: round(s.netUsd) }))
      .sort((a, b) => b.netUsd - a.netUsd);
    return {
      daily,
      services,
      windowStart: daily[0].date,
      windowEnd: daily[daily.length - 1].date,
    };
  } catch (err) {
    console.error("GCP billing query failed:", err);
    return null;
  }
}
