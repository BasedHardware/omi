"use client";

import { AdminPageHeader } from "@/components/dashboard/admin-page-header";
import Link from "next/link";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { BarChart3, ArrowRight } from "lucide-react";
import { useAdminAccess } from "@/hooks/useAdminAccess";
import PromptTester from "./prompt-tester";

export default function NotificationsPage() {
  // The tester loads one user's notifications and conversation context,
  // which needs users:content:read; without it the control would only 403.
  const { can } = useAdminAccess();
  return (
    <div className="space-y-6 p-6">
      <AdminPageHeader
        title="Proactive Notifications"
        description="Review notification performance and test prompts."
      />

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2 text-lg">
            <BarChart3 className="h-5 w-5" />
            Notification analytics
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <p className="text-sm text-muted-foreground">
            Notification volume, adoption, DAU overlap, and floating-bar CTR
            charts are on the classic analytics dashboard.
          </p>
          <Link
            href="/dashboard/classic"
            className="inline-flex items-center gap-2 rounded-md bg-primary px-4 py-2 text-sm font-medium text-primary-foreground transition-colors hover:bg-primary/90 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2"
          >
            Open classic analytics
            <ArrowRight className="h-4 w-4" />
          </Link>
        </CardContent>
      </Card>

      {can("users:content:read") ? <PromptTester /> : null}
    </div>
  );
}
