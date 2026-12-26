"use client";

import { useState } from "react";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { AllAffiliatesTab } from "./_components/all-affiliates-tab";
import { PendingPayoutsTab } from "./_components/pending-payouts-tab";
import { AffiliateDetailDialog } from "./_components/affiliate-detail-dialog";
import { AffiliateRequestsProvider } from "@/hooks/useAffiliateRequests";
import { Affiliate } from "@/hooks/useAffiliates";

export default function AffiliatesPage() {
  const [selected, setSelected] = useState<Affiliate | null>(null);

  const [tab, setTab] = useState("all");
  const [visitedPayouts, setVisitedPayouts] = useState(false);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-semibold leading-tight tracking-tight sm:text-3xl">
          Affiliates
        </h1>
        <p className="mt-1.5 text-sm leading-relaxed text-muted-foreground">
          Find an affiliate or review unpaid commissions.
        </p>
      </div>

      <AffiliateRequestsProvider>
        <Tabs
          value={tab}
          onValueChange={(next) => {
            setTab(next);
            if (next === "payouts") setVisitedPayouts(true);
          }}
          className="space-y-4"
        >
          <TabsList className="w-full sm:w-auto [&>button]:flex-1 [&>button]:px-1 [&>button]:text-xs sm:[&>button]:px-3 sm:[&>button]:text-sm">
            <TabsTrigger value="all">All Affiliates</TabsTrigger>
            <TabsTrigger value="payouts">Pending Payouts</TabsTrigger>
          </TabsList>

          <TabsContent value="all">
            <AllAffiliatesTab onSelect={setSelected} />
          </TabsContent>

          {/* Keep in-flight transfers and reconciliation notices when switching tabs. */}
          {visitedPayouts && (
            <TabsContent
              value="payouts"
              forceMount
              className="data-[state=inactive]:hidden"
            >
              <PendingPayoutsTab />
            </TabsContent>
          )}
        </Tabs>

        <AffiliateDetailDialog
          affiliateId={selected?.id ?? null}
          open={!!selected}
          onOpenChange={(open) => !open && setSelected(null)}
        />
      </AffiliateRequestsProvider>
    </div>
  );
}
