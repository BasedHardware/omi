import {
  LayoutGrid,
  Tv,
  Package2,
  MessageSquare,
  CheckSquare,
  CreditCard,
  DollarSign,
  Handshake,
  Building2,
  Users,
  Megaphone,
  Bell,
  MessageSquarePlus,
  Star,
  Rocket,
  FlaskConical,
  Truck,
  ShieldAlert,
  ThumbsDown,
  CalendarClock,
} from "lucide-react";

export const sections = [
  {
    title: "Overview",
    items: [
      { title: "Dashboard", href: "/dashboard", icon: LayoutGrid },
      { title: "TV wall links", href: "/dashboard/tv-links", icon: Tv },
    ],
  },
  {
    title: "Product",
    items: [
      { title: "Apps", href: "/dashboard/apps", icon: Package2 },
      {
        title: "Summary Apps",
        href: "/dashboard/summary-apps",
        icon: MessageSquare,
      },
      { title: "Reviews", href: "/dashboard/reviews", icon: CheckSquare },
      { title: "Prompts", href: "/dashboard/prompts", icon: MessageSquarePlus },
      { title: "Chat Lab", href: "/dashboard/chat-lab", icon: FlaskConical },
      { title: "Releases", href: "/dashboard/releases", icon: Rocket },
    ],
  },
  {
    title: "Finance",
    items: [
      {
        title: "Subscriptions",
        href: "/dashboard/subscriptions",
        icon: CreditCard,
      },
      { title: "App Payouts", href: "/dashboard/payouts", icon: DollarSign },
      { title: "Affiliates", href: "/dashboard/affiliates", icon: Handshake },
      { title: "Distributors", href: "/dashboard/distributors", icon: Truck },
    ],
  },
  {
    title: "Customers",
    items: [
      {
        title: "Announcements",
        href: "/dashboard/announcements",
        icon: Megaphone,
      },
      { title: "Notifications", href: "/dashboard/notifications", icon: Bell },
      { title: "CSAT", href: "/dashboard/csat", icon: Star },
      {
        title: "Negative Feedback",
        href: "/dashboard/feedback",
        icon: ThumbsDown,
      },
      { title: "Fair Use", href: "/dashboard/fair-use", icon: ShieldAlert },
    ],
  },
  {
    title: "Workspace",
    items: [
      {
        title: "Organizations",
        href: "/dashboard/organizations",
        icon: Building2,
      },
      { title: "Scheduled jobs", href: "/dashboard/ops", icon: CalendarClock },
      { title: "Team", href: "/dashboard/team", icon: Users },
    ],
  },
];

export function matchesPage(path: string, href: string) {
  return (
    path === href || (href !== "/dashboard" && path.startsWith(href + "/"))
  );
}

export function currentPage(path: string) {
  for (const section of sections) {
    const page = section.items.find(({ href }) => matchesPage(path, href));
    if (page) return { section: section.title, title: page.title };
  }
}
