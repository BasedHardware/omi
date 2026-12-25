"use client";

import { Star, Loader2, Plus, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { OmiApp } from "@/lib/services/omi-api/types";
import { useApps } from "@/hooks/useApps";
import Image from "next/image";
import { Card } from "@/components/ui/card";
import { AddPopularAppDialog } from "./add-popular-app-dialog";
import { useToast } from "@/hooks/use-toast";
import { useAuth } from "@/components/auth-provider";
import { useAuthFetch } from "@/hooks/useAuthToken";
import { useState } from "react";

export function PopularApps() {
  const { apps: allApps, isLoading, error, mutate } = useApps();
  const { toast } = useToast();
  const { user } = useAuth();
  const { fetchWithAuth } = useAuthFetch();
  const [removingAppId, setRemovingAppId] = useState<string | null>(null);

  const popularApps = allApps?.filter((app) => app.is_popular === true) || [];

  const handleRemovePopularApp = async (
    app: OmiApp,
    event: React.MouseEvent
  ) => {
    event.stopPropagation(); // Prevent navigation to app details

    if (!user) {
      toast({
        title: "Error",
        description: "You must be logged in to perform this action.",
        variant: "destructive",
      });
      return;
    }

    setRemovingAppId(app.id);
    try {
      // Call the API endpoint to remove app from popular
      const response = await fetchWithAuth(`/api/omi/apps/${app.id}/popular`, {
        method: "PATCH",
        body: JSON.stringify({ value: false }),
      });

      if (!response.ok) {
        const errorData = await response.json();
        throw new Error(
          errorData.error || "Failed to remove app from popular apps"
        );
      }

      // Show success toast
      toast({
        title: "Success",
        description: `${app.name} has been removed from popular apps.`,
      });

      // Refresh the apps data
      if (mutate) {
        await mutate();
      }
    } catch (error) {
      console.error("Error removing app from popular apps:", error);
      toast({
        title: "Error",
        description:
          error instanceof Error
            ? error.message
            : "Failed to remove app from popular apps. Please try again.",
        variant: "destructive",
      });
    } finally {
      setRemovingAppId(null);
    }
  };

  if (isLoading) {
    return (
      <div className="flex h-40 items-center justify-center">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  }

  if (error) {
    return (
      <div className="py-4 text-center text-destructive">
        Failed to load popular apps.{" "}
        {(error as any)?.message || "Unknown error"}
      </div>
    );
  }

  if (popularApps.length === 0) {
    return (
      <div className="py-10 text-center text-muted-foreground">
        No popular apps found.
      </div>
    );
  }

  return (
    <div className="space-y-4">
      <div className="mb-4 flex items-center gap-2">
        <Star className="h-5 w-5 fill-yellow-500 text-yellow-500" />
        <h2 className="text-lg font-semibold tracking-tight">Popular Apps</h2>
      </div>

      <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,8rem),1fr))] gap-3">
        {popularApps.map((app) => (
          <Card
            key={app.id}
            className="group relative flex min-h-[8rem] min-w-0 flex-col items-center justify-center p-3 pt-8 text-center transition-colors hover:bg-muted/50"
          >
            {/* Remove button */}
            <Button
              variant="ghost"
              size="sm"
              aria-label={`Remove ${app.name} from popular apps`}
              className="absolute right-1 top-1 h-8 w-8 p-0 text-muted-foreground transition-opacity hover:bg-destructive hover:text-destructive-foreground focus-visible:opacity-100 group-hover:opacity-100 [@media(hover:hover)]:opacity-0"
              onClick={(e) => handleRemovePopularApp(app, e)}
              disabled={removingAppId === app.id}
            >
              {removingAppId === app.id ? (
                <Loader2 className="h-3 w-3 animate-spin" />
              ) : (
                <X className="h-3 w-3" />
              )}
            </Button>

            <div className="mb-3 flex h-12 w-12 flex-shrink-0 items-center justify-center rounded-lg bg-primary/10">
              {app.image ? (
                <div className="relative h-8 w-8">
                  <Image
                    src={app.image || `https://via.placeholder.com/32`}
                    alt={`${app.name} logo`}
                    fill
                    sizes="32px"
                    className="rounded object-contain"
                    onError={(e) => {
                      const target = e.target as HTMLImageElement;
                      target.onerror = null;
                      target.src = `https://via.placeholder.com/32`;
                    }}
                  />
                </div>
              ) : (
                <span className="text-xl font-bold text-primary">
                  {app.name.charAt(0).toUpperCase()}
                </span>
              )}
            </div>
            <p className="w-full truncate text-sm font-medium">{app.name}</p>
          </Card>
        ))}

        <AddPopularAppDialog>
          <button
            type="button"
            className="group flex min-h-[8rem] min-w-0 cursor-pointer flex-col items-center justify-center rounded-xl border border-dashed border-muted-foreground/50 bg-card p-3 pt-8 text-center transition-colors hover:border-primary hover:bg-muted/30 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            <span className="mb-3 flex h-12 w-12 items-center justify-center rounded-lg bg-muted/50">
              <Plus className="h-6 w-6 text-muted-foreground group-hover:text-primary" />
            </span>
            <span className="text-sm font-medium text-muted-foreground group-hover:text-primary">
              Add Popular App
            </span>
          </button>
        </AddPopularAppDialog>
      </div>
    </div>
  );
}
