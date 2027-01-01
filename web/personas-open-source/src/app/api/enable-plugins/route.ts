import { enablePlugins } from '@/lib/server/enable-plugins.mjs';

export function POST(req: Request) {
  return enablePlugins(req);
}
