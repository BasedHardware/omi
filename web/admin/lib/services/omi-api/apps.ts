import omiApiClient from "./client";
import type { UnapprovedPublicAppResponse } from "./omiApi.generated";
import type { OmiApp } from "./types";

const APPS_ENDPOINT = "/v1/apps";

export function getApps(operatorUid: string): Promise<OmiApp[]> {
  return omiApiClient<OmiApp[]>("/v1/admin/apps", operatorUid, {
    cache: "no-store",
  });
}

// The versioned moderation endpoints are intentionally omitted from OpenAPI.
export function getUnapprovedApps(uid: string) {
  return omiApiClient<
    (UnapprovedPublicAppResponse & { review_version: string })[]
  >(`${APPS_ENDPOINT}/public/unapproved?review_versions=true`, uid, {
    cache: "no-store",
  });
}

export async function reviewApp(
  adminUid: string,
  appId: string,
  action: "approve" | "reject",
  ownerUid: string,
  reviewVersion: string
) {
  const query = new URLSearchParams({
    uid: ownerUid,
    review_version: reviewVersion,
  });
  await omiApiClient(
    `${APPS_ENDPOINT}/${encodeURIComponent(appId)}/${action}?${query}`,
    adminUid,
    { method: "PUT" }
  );
}
