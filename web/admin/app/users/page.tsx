import { redirect } from "next/navigation";
import { isUserGrowthPublic } from "@/lib/public-user-growth";
import UserCount from "./user-count";

// The switch is read per request, so opening or closing the page needs no build.
export const dynamic = "force-dynamic";

export default function UsersPage() {
  if (!isUserGrowthPublic()) redirect("/login");
  return <UserCount />;
}
