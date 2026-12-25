"use client";

import { useState } from "react";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  useAffiliatePayouts,
  AffiliatePayout,
} from "@/hooks/useAffiliatePayouts";
import { useAdminAccess } from "@/hooks/useAdminAccess";
import { formatCurrency } from "@/lib/utils";
import { AlertTriangle, CheckCircle, RefreshCw, Send } from "lucide-react";

export function PendingPayoutsTab() {
  const {
    affiliates,
    outcomes,
    requiresRefresh,
    loading,
    error,
    refresh,
    seconds,
    transfer,
    transferring,
    ordersLoading,
    ordersError,
    loadOrders,
  } = useAffiliatePayouts();
  const { can, error: accessError } = useAdminAccess();
  const canTransfer = !accessError && can("finance:write");
  const [confirmId, setConfirmId] = useState<number | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const confirmed = affiliates.find((row) => row.affiliate_id === confirmId);
  const busy = seconds > 0 || transferring !== null || ordersLoading !== null;
  const ready = affiliates.filter((row) => row.stripe_account_id);
  const waiting = affiliates.filter((row) => !row.stripe_account_id);
  const sum = (rows: AffiliatePayout[]) =>
    rows.reduce((total, row) => total + row.pending_amount, 0);

  async function handleTransfer(row: AffiliatePayout) {
    setNotice(null);
    const message = await transfer(row);
    if (message) setNotice(message);
    setConfirmId(null);
  }

  function orders(row: AffiliatePayout) {
    if (row.total_orders == null) {
      return (
        <Button
          variant="outline"
          size="sm"
          onClick={() => loadOrders(row.affiliate_id)}
          disabled={busy}
        >
          {ordersLoading === row.affiliate_id
            ? "Loading…"
            : ordersError === row.affiliate_id
            ? "Retry orders"
            : "View orders"}
        </Button>
      );
    }
    const sampled = (row.organic_orders ?? 0) + (row.ad_orders ?? 0);
    return (
      <div className="tabular-nums">
        <span>{row.total_orders} approved</span>
        {sampled > 0 && (
          <p className="text-xs text-muted-foreground">
            {row.total_orders > sampled ? `Sample of ${sampled} · ` : ""}
            {row.organic_orders} organic · {row.ad_orders} ads
          </p>
        )}
      </div>
    );
  }

  const reload = (
    <Button
      variant="outline"
      size="sm"
      disabled={busy || loading}
      onClick={() => {
        setNotice(null);
        refresh();
      }}
    >
      <RefreshCw className="mr-2 h-4 w-4" />
      Refresh
    </Button>
  );

  function group(rows: AffiliatePayout[], payable: boolean) {
    if (!rows.length) return null;
    return (
      <section className="min-w-0 space-y-3">
        <div className="flex items-center gap-2">
          <h2 className="text-lg font-semibold tracking-tight">
            {payable
              ? "Ready for transfer"
              : "Stripe setup or verification needed"}
          </h2>
          <Badge variant="secondary" className="tabular-nums">
            {rows.length}
          </Badge>
        </div>
        <div className="overflow-hidden rounded-xl border bg-card">
          <Table className="block tabular-nums lg:table">
            <TableHeader className="hidden bg-muted/40 lg:table-header-group">
              <TableRow>
                <TableHead>Affiliate</TableHead>
                <TableHead>{payable ? "Ref code" : "Payment method"}</TableHead>
                <TableHead>Orders</TableHead>
                {payable && (
                  <TableHead className="text-right">Earned</TableHead>
                )}
                {payable && <TableHead className="text-right">Paid</TableHead>}
                <TableHead className="text-right">Pending</TableHead>
                {payable && canTransfer && (
                  <TableHead>
                    <span className="sr-only">Action</span>
                  </TableHead>
                )}
              </TableRow>
            </TableHeader>
            <TableBody className="block lg:table-row-group">
              {rows.map((row) => (
                <TableRow
                  key={row.affiliate_id}
                  className="grid grid-cols-2 items-center gap-3 p-4 lg:table-row max-lg:[&>td]:min-w-0 max-lg:[&>td]:p-0"
                >
                  <TableCell className="col-span-2 [overflow-wrap:anywhere]">
                    <p className="font-medium">{row.name}</p>
                    <p className="text-xs text-muted-foreground">{row.email}</p>
                    {!payable && (
                      <code className="text-xs">{row.ref_code}</code>
                    )}
                  </TableCell>
                  <TableCell className="[overflow-wrap:anywhere]">
                    <span className="block text-xs text-muted-foreground lg:hidden">
                      {payable ? "Ref code" : "Payment"}
                    </span>
                    {payable ? (
                      <code className="text-xs">{row.ref_code}</code>
                    ) : (
                      <Badge variant="outline">
                        {row.payment_method || "None"}
                      </Badge>
                    )}
                  </TableCell>
                  <TableCell className="text-right lg:text-left">
                    {orders(row)}
                  </TableCell>
                  {payable && (
                    <TableCell className="lg:text-right">
                      <span className="block text-xs text-muted-foreground lg:hidden">
                        Earned
                      </span>
                      {row.total_earned == null
                        ? "N/A"
                        : formatCurrency(row.total_earned)}
                    </TableCell>
                  )}
                  {payable && (
                    <TableCell className="text-right">
                      <span className="block text-xs text-muted-foreground lg:hidden">
                        Paid
                      </span>
                      {row.total_paid == null
                        ? "N/A"
                        : formatCurrency(row.total_paid)}
                    </TableCell>
                  )}
                  <TableCell className="font-semibold lg:text-right">
                    <span className="block text-xs font-normal text-muted-foreground lg:hidden">
                      Pending
                    </span>
                    {formatCurrency(row.pending_amount)}
                  </TableCell>
                  {payable && canTransfer && (
                    <TableCell className="text-right">
                      <Button
                        size="sm"
                        disabled={busy || requiresRefresh}
                        onClick={() => setConfirmId(row.affiliate_id)}
                      >
                        <Send className="mr-2 h-3.5 w-3.5" />
                        Transfer
                      </Button>
                    </TableCell>
                  )}
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      </section>
    );
  }

  return (
    <div className="min-w-0 space-y-6">
      {Object.entries(outcomes).map(([id, outcome]) => (
        <div
          key={id}
          role={outcome.needsReview ? "alert" : "status"}
          className={`flex items-start gap-3 break-words rounded-lg border p-4 text-sm ${
            outcome.needsReview
              ? "border-amber-500/50 bg-amber-500/10"
              : "border-emerald-500/30 bg-emerald-500/5"
          }`}
        >
          {outcome.needsReview ? (
            <AlertTriangle className="h-5 w-5 shrink-0 text-amber-600" />
          ) : (
            <CheckCircle className="h-5 w-5 shrink-0 text-emerald-600" />
          )}
          <span className="min-w-0">{outcome.message}</span>
        </div>
      ))}
      {notice && (
        <p role="alert" className="text-sm font-medium">
          {notice}
        </p>
      )}
      {loading ? (
        <div className="space-y-3" aria-label="Loading pending payouts">
          <Skeleton className="h-28" />
          <Skeleton className="h-60" />
        </div>
      ) : error ? (
        <Card>
          <CardContent className="flex flex-wrap items-center justify-between gap-4 pt-6">
            <div role="alert">
              <h2 className="font-semibold">Couldn’t load pending payouts</h2>
              <p className="text-sm text-muted-foreground">{error}</p>
            </div>
            {reload}
          </CardContent>
        </Card>
      ) : (
        <>
          <section
            aria-label="Payout summary"
            className="flex flex-wrap items-center justify-between gap-5 rounded-xl border bg-muted/30 p-5"
          >
            <dl className="flex w-full flex-wrap gap-x-3 gap-y-4 tabular-nums sm:flex sm:w-auto sm:flex-wrap sm:items-center sm:gap-x-10">
              <div className="w-full sm:w-auto">
                <dt className="text-sm text-muted-foreground">
                  Pending in queue
                </dt>
                <dd className="text-3xl font-semibold tracking-tight">
                  {formatCurrency(sum(affiliates))}
                </dd>
              </div>
              <div>
                <dt className="text-sm text-muted-foreground">
                  Ready · {ready.length}
                </dt>
                <dd className="text-xl font-medium">
                  {formatCurrency(sum(ready))}
                </dd>
              </div>
              <div>
                <dt className="text-sm text-muted-foreground">
                  Unverified · {waiting.length}
                </dt>
                <dd className="text-xl font-medium">
                  {formatCurrency(sum(waiting))}
                </dd>
              </div>
            </dl>
            {reload}
          </section>
          {group(ready, true)}
          {group(waiting, false)}
          {!affiliates.length && (
            <p className="text-sm text-muted-foreground">
              No other payouts at or above the $10 minimum.
            </p>
          )}
        </>
      )}
      <Dialog
        open={canTransfer && !!confirmed && !loading}
        onOpenChange={(open) => {
          if (!open && transferring === null) setConfirmId(null);
        }}
      >
        <DialogContent className="max-h-[90dvh] w-[calc(100%-2rem)] overflow-y-auto [overflow-wrap:anywhere]">
          <DialogHeader>
            <DialogTitle>Confirm Transfer</DialogTitle>
            <DialogDescription>
              Review the destination and amount before sending.
            </DialogDescription>
          </DialogHeader>
          {confirmed && (
            <dl className="space-y-4 text-sm">
              <div>
                <dt className="text-muted-foreground">Affiliate</dt>
                <dd className="break-words">
                  {confirmed.name} · {confirmed.email}
                </dd>
              </div>
              <div>
                <dt className="text-muted-foreground">Stripe account</dt>
                <dd className="break-all font-mono">
                  {confirmed.stripe_account_id}
                </dd>
              </div>
              <div>
                <dt className="mb-1 text-muted-foreground">Orders</dt>
                <dd>{orders(confirmed)}</dd>
              </div>
              <div className="flex items-center justify-between border-t pt-4">
                <dt>Amount</dt>
                <dd className="text-2xl font-semibold tabular-nums">
                  {formatCurrency(confirmed.pending_amount)}
                </dd>
              </div>
            </dl>
          )}
          {seconds > 0 && (
            <p role="status" className="text-sm">
              Wait {seconds}s before confirming.
            </p>
          )}
          <DialogFooter>
            <Button
              variant="outline"
              disabled={transferring !== null}
              onClick={() => setConfirmId(null)}
            >
              Cancel
            </Button>
            <Button
              disabled={busy || requiresRefresh}
              onClick={() => confirmed && handleTransfer(confirmed)}
            >
              {transferring !== null ? "Sending…" : "Confirm Transfer"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
