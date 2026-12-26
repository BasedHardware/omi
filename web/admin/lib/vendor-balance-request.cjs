/** @typedef {typeof import("./vendor-balance-query.json")} Contract */

class VendorBalanceIdentityMismatch extends Error {}

/**
 * Build the Jobs API request for both serving and Release qualification.
 * Keep this module free of runtime imports so Release can run the same reviewed
 * implementation with only the candidate contract and the probe date.
 * @param {Contract} contract
 * @param {string} today
 * @param {{days?: number, uncached?: boolean}} [options]
 */
function vendorBalanceRequest(contract, today, { days, uncached = false } = {}) {
  const { configuration, location, projectId, servingPrincipal } = contract;
  const { query } = configuration;
  return {
    location,
    projectId,
    servingPrincipal,
    configuration: {
      ...configuration,
      query: {
        ...query,
        query: query.query.join("\n"),
        useQueryCache: uncached ? false : query.useQueryCache,
        queryParameters: query.queryParameters.map((parameter) => ({
          ...parameter,
          parameterValue:
            parameter.name === "today"
              ? { value: today }
              : parameter.name === "days" && days !== undefined
              ? { value: String(days) }
              : parameter.parameterValue,
        })),
      },
    },
  };
}

/**
 * @param {import("@google-cloud/bigquery").BigQuery} client
 * @param {Contract} contract
 * @param {string} today
 * @param {{days?: number, enforceIdentity: boolean}} options
 */
async function readVendorBalanceRows(client, contract, today, { days, enforceIdentity }) {
  const { configuration, location, projectId, servingPrincipal } =
    vendorBalanceRequest(contract, today, { days });
  if (enforceIdentity) {
    const credentials = await client.authClient.getCredentials();
    if (credentials.client_email !== servingPrincipal || client.projectId !== projectId) {
      throw new VendorBalanceIdentityMismatch();
    }
  }
  const [job] = await client.createJob({ location, configuration });
  const [rows] = await job.getQueryResults();
  return rows;
}

module.exports = { readVendorBalanceRows, vendorBalanceRequest, VendorBalanceIdentityMismatch };
