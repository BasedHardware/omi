/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Public share origin for conversation links (#4339). Default https://h.omi.me */
  readonly VITE_OMI_SHARE_BASE_URL?: string
  /** Self-hosted build flag ('1'): hides Omi-cloud-only surfaces (Plan & Usage,
   *  marketplace, Omi-side OAuth connectors, hosted MCP). See lib/selfHosted.ts. */
  readonly VITE_SELF_HOSTED?: string
}
