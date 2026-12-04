// Whether this is a private/self-hosted build (VITE_SELF_HOSTED=1 at build
// time). Such builds talk to their own backend, so surfaces that can only work
// against Omi's cloud (billing, marketplace, Omi-side OAuth connectors, hosted
// MCP) are hidden instead of left to fail.
export function isSelfHosted(): boolean {
  return import.meta.env.VITE_SELF_HOSTED === '1'
}
