"use client";

import { DashboardStats } from "@/components/dashboard/stats";
import { PopularApps } from "@/components/dashboard/popular-apps";
import { AppsList } from "@/components/dashboard/apps-list";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { ArrowRight } from "lucide-react";
import Link from "next/link";
import { useApps } from "@/hooks/useApps";
import { useState } from "react";

const Spinner = () => (
  <div className="mx-auto my-8 h-8 w-8 animate-spin rounded-full border-b-2 border-primary"></div>
);

export function WelcomeOverview() {
  const { apps, isLoading, error } = useApps();
  const [selectedAppIds, setSelectedAppIds] = useState<Set<string>>(new Set());

  const errorMessage =
    error && (error as any)?.message ? (error as any).message : null;

  return (
    <div className="space-y-4">
      <DashboardStats />

      <Card>
        <CardContent className="pt-6">
          <PopularApps />
        </CardContent>
      </Card>

      <div className="rounded-xl border bg-card">
        <div className="space-y-4 p-4 sm:p-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-lg font-semibold tracking-tight">
              Latest Apps
            </h2>
            <Button variant="ghost" asChild>
              <Link href="#app-catalog" className="gap-2">
                View All Apps <ArrowRight className="h-4 w-4" />
              </Link>
            </Button>
          </div>
          {isLoading ? (
            <div className="flex min-h-[200px] items-center justify-center">
              <Spinner />
            </div>
          ) : errorMessage ? (
            <p className="py-4 text-center text-destructive">{errorMessage}</p>
          ) : !apps || apps.length === 0 ? (
            <p>No apps found.</p>
          ) : (
            <AppsList
              apps={apps}
              limit={5}
              minimal
              selectedAppIds={selectedAppIds}
              onSelectedAppIdsChange={setSelectedAppIds}
            />
          )}
        </div>
      </div>
    </div>
  );
}
