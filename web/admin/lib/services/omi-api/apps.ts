import omiApiClient, { adminInit } from "./client";
import {
  delete_app_v1_apps__app_id__delete,
  get_app_details_v1_apps__app_id__get,
  get_apps_v1_apps_get,
  type UnapprovedPublicAppResponse,
} from "./omiApi.generated";
import type { OmiApp, OmiAppInput } from "./types";

const APPS_ENDPOINT = "/v1/apps";

/**
 * Fetches a list of all apps.
 * @param uid - The UID of the authenticated user.
 */
export async function getApps(uid: string): Promise<OmiApp[]> {
  return get_apps_v1_apps_get({}, {}, adminInit(uid));
}

/**
 * Fetches a single app by its ID.
 * @param uid - The UID of the authenticated user.
 */
export async function getAppById(uid: string, appId: string): Promise<OmiApp> {
  return get_app_details_v1_apps__app_id__get(
    { app_id: appId },
    {},
    adminInit(uid)
  );
}

/**
 * Creates a new app.
 * @param uid - The UID of the authenticated user.
 */
export async function createApp(
  uid: string,
  appData: OmiAppInput
): Promise<OmiApp> {
  // Not wired: POST /v1/apps needs multipart form+file; generated client omits body.
  return await omiApiClient<OmiApp>(APPS_ENDPOINT, uid, {
    method: "POST",
    body: appData,
  });
}

/**
 * Updates an existing app.
 * @param uid - The UID of the authenticated user.
 */
export async function updateApp(
  uid: string,
  appId: string,
  appData: Partial<OmiAppInput>
): Promise<OmiApp> {
  // Not wired: PATCH /v1/apps/{id} needs multipart form; generated client omits body.
  const endpoint = `${APPS_ENDPOINT}/${appId}`;
  return await omiApiClient<OmiApp>(endpoint, uid, {
    method: "PATCH",
    body: appData,
  });
}

/**
 * Deletes an app by its ID.
 * @param uid - The UID of the authenticated user.
 */
export async function deleteApp(uid: string, appId: string): Promise<void> {
  await delete_app_v1_apps__app_id__delete(
    { app_id: appId },
    {},
    adminInit(uid)
  );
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
