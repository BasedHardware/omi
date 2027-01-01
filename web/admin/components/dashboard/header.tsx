"use client";

import { ChevronRight } from "lucide-react";
import { usePathname } from "next/navigation";
import { ThemeToggle } from "@/components/ui/theme-toggle";
import { useAdminAccess } from "@/hooks/useAdminAccess";
import { currentPage } from "./navigation";

export function DashboardHeader() {
  const page = currentPage(usePathname() ?? "");
  const { access } = useAdminAccess();
  return (
    <header className="flex h-14 shrink-0 items-center justify-between gap-3 border-b bg-card px-4 md:px-6">
      <div className="flex min-w-0 items-center gap-2 text-sm">
        {page && (
          <span className="hidden items-center gap-2 text-muted-foreground sm:flex">
            {page.section}
            <ChevronRight size={14} />
          </span>
        )}
        <span className="truncate font-medium">
          {page?.title ?? "Omi Admin"}
        </span>
      </div>
      <div className="flex shrink-0 items-center gap-3">
        {access?.roleLabel && (
          <span className="hidden border-r pr-4 text-sm text-muted-foreground sm:block">
            {access.roleLabel}
          </span>
        )}
        <ThemeToggle />
      </div>
    </header>
  );
}
