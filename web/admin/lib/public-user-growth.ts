/**
 * Owns whether user growth (`/users`, `/api/public/user-growth`) is readable without sign-in.
 * Closed unless the service sets `ADMIN_PUBLIC_USER_GROWTH=on`: user counts are company metrics.
 */
export function isUserGrowthPublic(): boolean {
  return process.env.ADMIN_PUBLIC_USER_GROWTH === "on";
}
