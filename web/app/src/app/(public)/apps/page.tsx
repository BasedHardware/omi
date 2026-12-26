'use client';

import { transformToPlugin } from '@/lib/api/public';
import { useMarketplaceApps, MarketplaceRetry } from './useMarketplaceApps';
import AppList from '@/components/marketplace/AppList';
import { PromoCard } from '@/components/marketplace/PromoCard';
import { CollectionPageJsonLd } from '@/components/seo/JsonLd';
import { registerMoonshineRoute } from '@/moonshine/register-client-route';

export default function AppsMarketplacePage() {
  const { apps, failed, retry } = useMarketplaceApps();

  return (
    <div className="min-h-screen bg-[#0B0F17]">
      <CollectionPageJsonLd
        name="Omi App Store"
        description="Explore and install AI-powered apps for Omi. Enhance your experience with productivity tools, conversation insights, and more."
        url="/apps"
      />
      {apps && (
        <>
          <AppList initialPlugins={apps.map(transformToPlugin)} initialStats={[]} />
          <PromoCard />
        </>
      )}
      {failed && <MarketplaceRetry retry={retry} partial={Boolean(apps?.length)} />}
    </div>
  );
}

registerMoonshineRoute('/apps', AppsMarketplacePage, 'public');
