"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useState, useEffect } from "react";
import {
  LayoutGrid,
  Package2,
  Users,
  LogOut,
  CreditCard,
  CheckSquare,
  DollarSign,
  Building2,
  MessageSquare,
  ChevronLeft,
  ChevronRight,
  Megaphone,
  Truck,
  Bell,
  ShieldAlert,
  ThumbsDown,
  FlaskConical,
  Rocket,
  Handshake,
  Star,
  MessageSquarePlus,
  Tv,
  CalendarClock,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { useAuth } from "@/components/auth-provider";
import { useAdminAccess } from "@/hooks/useAdminAccess";
import { pageScope } from "@/lib/admin-access";

export function DashboardSidebar() {
  const pathname = usePathname();
  const { signOut } = useAuth();
  const { access, error: accessError } = useAdminAccess();
  const [isCollapsed, setIsCollapsed] = useState(false);

  // A phone should always start with room for the page. Opening its menu
  // does not overwrite the desktop preference.
  useEffect(() => {
    const narrow = window.matchMedia?.("(max-width: 767px)");
    const sync = () => {
      setIsCollapsed(
        narrow?.matches || localStorage.getItem("sidebarCollapsed") === "true"
      );
    };
    sync();
    narrow?.addEventListener?.("change", sync);
    return () => narrow?.removeEventListener?.("change", sync);
  }, []);

  const toggleCollapse = () => {
    const newState = !isCollapsed;
    setIsCollapsed(newState);
    if (!window.matchMedia?.("(max-width: 767px)").matches) {
      localStorage.setItem("sidebarCollapsed", String(newState));
    }
  };

  const navItems = [
    {
      title: "Dashboard",
      href: "/dashboard",
      icon: LayoutGrid,
    },
    {
      title: "TV wall links",
      href: "/dashboard/tv-links",
      icon: Tv,
    },
    {
      title: "Apps",
      href: "/dashboard/apps",
      icon: Package2,
    },
    {
      title: "Summary Apps",
      href: "/dashboard/summary-apps",
      icon: MessageSquare,
    },
    {
      title: "Reviews",
      href: "/dashboard/reviews",
      icon: CheckSquare,
    },
    {
      title: "Subscriptions",
      href: "/dashboard/subscriptions",
      icon: CreditCard,
    },
    {
      title: "App Payouts",
      href: "/dashboard/payouts",
      icon: DollarSign,
    },
    {
      title: "Affiliates",
      href: "/dashboard/affiliates",
      icon: Handshake,
    },
    {
      title: "Organizations",
      href: "/dashboard/organizations",
      icon: Building2,
    },
    {
      title: "Team",
      href: "/dashboard/team",
      icon: Users,
    },
    {
      title: "Announcements",
      href: "/dashboard/announcements",
      icon: Megaphone,
    },
    {
      title: "Notifications",
      href: "/dashboard/notifications",
      icon: Bell,
    },
    {
      title: "Prompts",
      href: "/dashboard/prompts",
      icon: MessageSquarePlus,
    },
    {
      title: "CSAT",
      href: "/dashboard/csat",
      icon: Star,
    },
    {
      title: "Releases",
      href: "/dashboard/releases",
      icon: Rocket,
    },
    {
      title: "Chat Lab",
      href: "/dashboard/chat-lab",
      icon: FlaskConical,
    },
    {
      title: "Distributors",
      href: "/dashboard/distributors",
      icon: Truck,
    },
    {
      title: "Fair Use",
      href: "/dashboard/fair-use",
      icon: ShieldAlert,
    },
    {
      title: "Negative Feedback",
      href: "/dashboard/feedback",
      icon: ThumbsDown,
    },
    {
      title: "Scheduled jobs",
      href: "/dashboard/ops",
      icon: CalendarClock,
    },
  ];

  // Hide pages the viewer's role cannot use; the server enforces regardless.
  // If access cannot be loaded, show everything and let each page's API answer.
  const visibleItems = access
    ? navItems.filter((item) => {
        const scope = pageScope(item.href);
        return !scope || access.scopes.includes(scope);
      })
    : accessError
    ? navItems
    : [];

  const handleLogout = async () => {
    await signOut();
  };

  return (
    <aside
      className={cn(
        "sticky top-0 z-20 flex h-screen flex-shrink-0 flex-col border-r bg-card transition-all duration-300",
        isCollapsed ? "w-16" : "w-64"
      )}
    >
      <div
        className={cn(
          "relative flex h-14 items-center border-b transition-all duration-300",
          isCollapsed ? "justify-center px-2" : "justify-between px-4"
        )}
      >
        <Link
          href="/dashboard"
          className={cn(
            "flex items-center space-x-2 font-semibold transition-all duration-200",
            isCollapsed ? "justify-center" : "justify-start"
          )}
        >
          <Package2 className="h-6 w-6 flex-shrink-0" />
          <span
            className={cn(
              "whitespace-nowrap transition-opacity duration-200",
              isCollapsed ? "w-0 overflow-hidden opacity-0" : "opacity-100"
            )}
          >
            OMI Admin
          </span>
        </Link>
        <Button
          variant="ghost"
          size="icon"
          className={cn(
            "h-8 w-8 flex-shrink-0",
            isCollapsed &&
              "absolute -right-3 top-1/2 z-10 translate-y-[-50%] rounded-full border border-border bg-background shadow-sm"
          )}
          onClick={toggleCollapse}
          aria-label={isCollapsed ? "Expand sidebar" : "Collapse sidebar"}
        >
          {isCollapsed ? (
            <ChevronRight className="h-4 w-4" />
          ) : (
            <ChevronLeft className="h-4 w-4" />
          )}
        </Button>
      </div>
      <div className="flex min-h-0 flex-1 flex-col justify-between overflow-y-auto py-6">
        <nav className="space-y-1 px-2">
          {visibleItems.map((item) => (
            <Link
              key={item.href}
              href={item.href}
              className={cn(
                "flex items-center rounded-md px-2 py-2 text-sm font-medium transition-colors",
                isCollapsed ? "justify-center" : "justify-start",
                pathname === item.href
                  ? "bg-primary/10 text-primary"
                  : "text-foreground hover:bg-accent hover:text-accent-foreground"
              )}
              title={isCollapsed ? item.title : undefined}
            >
              <item.icon className="h-5 w-5 flex-shrink-0" />
              <span
                className={cn(
                  "transition-opacity duration-200",
                  isCollapsed
                    ? "ml-0 w-0 overflow-hidden opacity-0"
                    : "ml-3 opacity-100"
                )}
              >
                {item.title}
              </span>
            </Link>
          ))}
        </nav>
        <div className="space-y-1 px-2">
          <Button
            variant="ghost"
            className={cn(
              "w-full text-muted-foreground transition-colors",
              isCollapsed ? "justify-center" : "justify-start"
            )}
            onClick={handleLogout}
            title={isCollapsed ? "Log out" : undefined}
          >
            <LogOut className="h-5 w-5 flex-shrink-0" />
            <span
              className={cn(
                "transition-opacity duration-200",
                isCollapsed
                  ? "ml-0 w-0 overflow-hidden opacity-0"
                  : "ml-3 opacity-100"
              )}
            >
              Log out
            </span>
          </Button>
        </div>
      </div>
    </aside>
  );
}
