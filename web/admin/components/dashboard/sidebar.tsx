"use client";

import Image from "next/image";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, useEffect, useRef } from "react";
import { LogOut, PanelLeftClose, PanelLeftOpen, Search } from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/components/auth-provider";
import { useAdminAccess } from "@/hooks/useAdminAccess";
import { pageScope } from "@/lib/admin-access";
import { sections, matchesPage } from "./navigation";

const mobileQuery = "(max-width: 767px)";

export function DashboardSidebar() {
  const pathname = usePathname();
  const { signOut } = useAuth();
  const { access, error: accessError } = useAdminAccess();
  const [collapsed, setCollapsed] = useState(false);
  const [mobile, setMobile] = useState(false);
  const [query, setQuery] = useState("");
  const toggle = useRef<HTMLButtonElement>(null);

  // A temporary phone menu should never replace the desktop preference.
  useEffect(() => {
    const media = window.matchMedia?.(mobileQuery);
    function sync() {
      const narrow = !!media?.matches;
      setMobile(narrow);
      setQuery("");
      try {
        setCollapsed(
          narrow || localStorage.getItem("sidebarCollapsed") === "true"
        );
      } catch {
        setCollapsed(narrow);
      }
    }
    sync();
    media?.addEventListener?.("change", sync);
    return () => media?.removeEventListener?.("change", sync);
  }, []);

  useEffect(() => {
    if (mobile) setCollapsed(true);
    setQuery("");
  }, [pathname, mobile]);

  function toggleSidebar() {
    setQuery("");
    setCollapsed(!collapsed);
    if (!mobile) {
      try {
        localStorage.setItem("sidebarCollapsed", String(!collapsed));
      } catch {
        // The in-memory preference still works with storage disabled.
      }
    }
  }

  const filter = collapsed ? "" : query.trim().toLowerCase();
  const visible = sections
    .map((section) => ({
      ...section,
      items: section.items.filter((item) => {
        const scope = pageScope(item.href);
        // Keep the existing server-enforced fallback during access errors.
        const allowed = access
          ? !scope || access.scopes.includes(scope)
          : !!accessError;
        return (
          allowed &&
          (section.title + " " + item.title).toLowerCase().includes(filter)
        );
      }),
    }))
    .filter((section) => section.items.length);
  const open = mobile && !collapsed;
  const toggleLabel = collapsed ? "Expand sidebar" : "Collapse sidebar";

  return (
    <div className="relative z-20 w-16 shrink-0 md:w-auto">
      {open && (
        <div
          className="fixed inset-0 bg-slate-950/50 md:hidden"
          aria-hidden
          onClick={() => {
            setCollapsed(true);
            toggle.current?.focus();
          }}
        />
      )}
      <aside
        className={cn(
          "relative flex h-[100dvh] flex-col border-r bg-card",
          collapsed ? "w-16" : "w-64",
          open && "shadow-xl"
        )}
        onBlur={(e) => {
          if (
            open &&
            e.relatedTarget &&
            !e.currentTarget.contains(e.relatedTarget)
          )
            setCollapsed(true);
        }}
        onKeyDown={(e) => {
          if (e.key !== "Escape") return;
          if (query) setQuery("");
          else if (open) {
            setCollapsed(true);
            toggle.current?.focus();
          }
        }}
      >
        <div
          className={cn(
            "flex h-16 shrink-0 items-center justify-between px-4",
            collapsed && "justify-center px-2"
          )}
        >
          {!collapsed && (
            <Link
              href="/dashboard"
              aria-label="Omi Admin home"
              className="flex items-center gap-2.5"
              onClick={() => {
                if (mobile) setCollapsed(true);
              }}
            >
              <Image
                src="/images/omi.png"
                width={32}
                height={32}
                alt=""
                className="rounded-[10px] bg-black"
              />
              <span className="text-xl font-bold tracking-tight">
                omi{" "}
                <span className="font-normal text-muted-foreground">Admin</span>
              </span>
            </Link>
          )}
          <Button
            ref={toggle}
            variant="ghost"
            size="icon"
            onClick={toggleSidebar}
            aria-label={toggleLabel}
            aria-expanded={!collapsed}
            title={toggleLabel}
            className="text-muted-foreground"
          >
            {collapsed ? (
              <PanelLeftOpen size={19} />
            ) : (
              <PanelLeftClose size={18} />
            )}
          </Button>
        </div>
        {!collapsed && (
          <label className="mx-3 mb-4 flex items-center gap-2 rounded-lg border bg-background px-3 text-muted-foreground focus-within:ring-2 focus-within:ring-ring">
            <Search size={16} className="shrink-0" />
            <input
              type="search"
              aria-label="Filter pages"
              placeholder="Filter pages"
              className="h-9 min-w-0 flex-1 bg-transparent text-sm text-foreground outline-none placeholder:text-muted-foreground"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </label>
        )}
        <nav
          aria-label="Admin pages"
          className={cn(
            "min-h-0 flex-1 space-y-5 overflow-y-auto px-3 pb-4",
            collapsed && "space-y-2 px-2"
          )}
        >
          {visible.map((section) => (
            <div
              key={section.title}
              role="group"
              aria-label={section.title}
              className={cn(
                collapsed && "border-t pt-2 first:border-0 first:pt-0"
              )}
            >
              {!collapsed && (
                <div className="mb-1.5 px-3 text-[11px] font-semibold uppercase tracking-[0.11em] text-muted-foreground">
                  {section.title}
                </div>
              )}
              {section.items.map((item) => {
                const active = matchesPage(pathname ?? "", item.href);
                return (
                  <Link
                    key={item.href}
                    href={item.href}
                    aria-label={item.title}
                    aria-current={active ? "page" : undefined}
                    title={collapsed ? item.title : undefined}
                    onClick={() => {
                      setQuery("");
                      if (mobile) setCollapsed(true);
                    }}
                    className={cn(
                      "flex min-h-[44px] items-center gap-3 rounded-lg px-3 text-sm font-medium transition-colors focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring md:min-h-[36px]",
                      collapsed && "justify-center px-0",
                      active
                        ? "bg-accent font-semibold text-accent-foreground"
                        : "text-foreground/80 hover:bg-muted hover:text-foreground"
                    )}
                  >
                    <item.icon
                      size={17}
                      strokeWidth={1.75}
                      className={cn(!active && "text-muted-foreground")}
                    />
                    {!collapsed && item.title}
                  </Link>
                );
              })}
            </div>
          ))}
          {!visible.length && !collapsed && (
            <p role="status" className="px-3 text-sm text-muted-foreground">
              {!access && !accessError ? "Loading pages…" : "No matching pages"}
            </p>
          )}
        </nav>
        <div className="shrink-0 border-t p-2">
          <Button
            variant="ghost"
            className={cn(
              "w-full gap-3 text-muted-foreground",
              collapsed ? "justify-center px-0" : "justify-start"
            )}
            onClick={() => signOut()}
            aria-label="Log out"
            title={collapsed ? "Log out" : undefined}
          >
            <LogOut size={17} />
            {!collapsed && "Log out"}
          </Button>
        </div>
      </aside>
    </div>
  );
}
