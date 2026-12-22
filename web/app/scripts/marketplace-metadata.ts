export function marketplaceLinks(url: URL, canonical?: string, image?: string) {
  // The public load balancer terminates TLS before forwarding to Bun.
  const origin =
    url.hostname === 'app.omi.me' || url.hostname === 'home.omi.me'
      ? 'https://' + url.host
      : url.origin;
  return {
    canonical: canonical ? origin + canonical : undefined,
    image: image ? new URL(image, origin).href : undefined,
  };
}
