"use client";

import { useLayoutEffect, useRef, useState } from "react";
import { Download, Loader2 } from "lucide-react";
import { useAuth } from "@/components/auth-provider";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { useAdminAccess } from "@/hooks/useAdminAccess";
import { subscriptionCsv } from "@/lib/subscription-csv";

interface Props {
  status: string;
  search: string;
  read: (url: string, init?: RequestInit) => Promise<Response>;
  disabled: boolean;
}

function download(csv: Blob, status: string) {
  const link = document.createElement("a");
  const url = URL.createObjectURL(csv);
  try {
    link.href = url;
    link.download = `omi-subscriptions-${status}-${new Date()
      .toISOString()
      .slice(0, 10)}.csv`;
    document.body.appendChild(link);
    link.click();
  } finally {
    link.remove();
    // Let the browser start consuming the blob before releasing it.
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}

export function SubscriptionExport(props: Props) {
  const { user, loading } = useAuth();
  const { access, can } = useAdminAccess();
  if (loading || !user || user.uid !== access?.uid || !can("finance:read"))
    return null;
  return <ExportDialog key={user.uid} viewer={user.uid} {...props} />;
}

function ExportDialog({
  viewer,
  status,
  search,
  read,
  disabled,
}: Props & { viewer: string }) {
  const [open, setOpen] = useState(false);
  const [progress, setProgress] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const active = useRef<symbol | null>(null);
  // Invalidate immediately on unmount, including access changes and sign-out.
  useLayoutEffect(
    () => () => {
      active.current = null;
    },
    []
  );

  function changeOpen(next: boolean) {
    active.current = null;
    setOpen(next);
    setProgress(null);
    setMessage("");
  }

  async function prepare() {
    if (active.current || disabled) return;
    const operation = Symbol();
    active.current = operation;
    const current = () => active.current === operation;
    setProgress("Reading subscriptions…");
    setMessage("");
    try {
      const result = await subscriptionCsv({
        viewer,
        status,
        search,
        read,
        current,
        progress: (scanned, matches) =>
          setProgress(`Checked ${scanned} subscriptions · ${matches} matched`),
      });
      if (!result || !current()) return;
      if (!result.matches) {
        setMessage("No subscriptions match these filters. No file downloaded.");
        return;
      }
      download(result.csv, status);
      changeOpen(false);
    } catch {
      if (current())
        setMessage(
          "Couldn’t export every page. No file downloaded. Try again."
        );
    } finally {
      if (current()) {
        active.current = null;
        setProgress(null);
      }
    }
  }

  return (
    <Dialog open={open} onOpenChange={changeOpen}>
      <DialogTrigger asChild>
        <Button variant="outline" disabled={disabled}>
          <Download className="mr-2 h-4 w-4" />
          Export CSV
        </Button>
      </DialogTrigger>
      <DialogContent className="max-w-[calc(100vw-2rem)] rounded-xl sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Export subscriptions</DialogTitle>
          <DialogDescription>
            Includes matching subscriptions across all pages, with customer
            names and emails. Each price has its own row. Keep the file private.
          </DialogDescription>
        </DialogHeader>
        <dl className="grid min-w-0 grid-cols-[auto_minmax(0,1fr)] gap-x-5 gap-y-2 rounded-lg border p-4 text-sm">
          <dt className="text-muted-foreground">Status</dt>
          <dd className="capitalize">
            {status === "all" ? "All statuses" : status.replaceAll("_", " ")}
          </dd>
          <dt className="text-muted-foreground">Search</dt>
          <dd className="break-words">
            {search.trim() || "Any name, email or ID"}
          </dd>
        </dl>
        {progress && (
          <p role="status" className="flex items-center gap-2 text-sm">
            <Loader2 className="h-4 w-4 motion-safe:animate-spin" />
            {progress}
          </p>
        )}
        {message && (
          <p role="alert" className="text-sm">
            {message}
          </p>
        )}
        <DialogFooter className="gap-2">
          <Button variant="outline" onClick={() => changeOpen(false)}>
            Cancel
          </Button>
          <Button onClick={prepare} disabled={disabled || !!progress}>
            {progress ? "Preparing…" : "Download CSV"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
