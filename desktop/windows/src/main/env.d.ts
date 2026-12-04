/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Sentry DSN for main-process error reporting. Unset → reporting disabled. */
  readonly MAIN_VITE_SENTRY_DSN?: string
  /** Omi backend base URL (shared VITE_ prefix — visible to all processes).
   *  Main uses it for the sign-in authorize/token endpoints. */
  readonly VITE_OMI_API_BASE?: string
  /** Self-hosted builds: disables the auto-updater (MAIN_VITE_OMI_UPDATER_DISABLED=1), so a
   *  feed update cannot replace a private build with the stock app. */
  readonly MAIN_VITE_OMI_UPDATER_DISABLED?: string
  /** Self-hosted builds use slower private inference hosts for background assistant calls. */
  readonly MAIN_VITE_SELF_HOSTED?: string
  /** Self-hosted builds: WebSocket base for the STT lane (omiListen.ts). */
  readonly VITE_OMI_LISTEN_WS_BASE?: string
  /** Self-hosted builds: main accepts the Auth Emulator's unsigned (alg none) ID
   *  tokens, after checking iss/aud/exp. Never set on a production build. */
  readonly MAIN_VITE_OMI_AUTH_EMULATOR?: string
  /** Self-hosted builds: Firebase Auth Emulator URL the renderer SDK connects to. */
  readonly VITE_FIREBASE_AUTH_EMULATOR_URL?: string
  /** Self-hosted builds: extra connect-src origins for the renderer CSP
   *  (index.html). Space-separated origins; unset in production. */
  readonly VITE_CONNECT_SRC_EXTRA?: string
  /** Firebase project id (shared VITE_ prefix — frozen into the main bundle at
   *  build time). Main verifies the relayed Firebase ID token's aud/iss against
   *  it (auth/firebaseIdToken.ts); it must come from here, never the renderer. */
  readonly VITE_FIREBASE_PROJECT_ID?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}

declare namespace NodeJS {
  interface ProcessEnv {
    /** '1' enables bench mode: run the fixed workload after load, then quit. */
    OMI_BENCH?: string
    /** '1' enables animation bench: record startup-animation jank, then quit
     *  (skips the DB/IPC workload so it can't pollute frame timing). */
    OMI_ANIM_BENCH?: string
    /** Absolute path to the perf JSONL log. When unset, perf marks are no-ops. */
    OMI_PERF_LOG?: string
    /** Override the SQLite file path (used to point at the throwaway bench DB). */
    OMI_DB_PATH?: string
    /** The desktop-automation bridge (snapshot → plan → approve → execute real
     *  Windows UI actions) is ON by default. Set OMI_AUTOMATION='0' to disable it
     *  (kill-switch for builds that don't want the experimental feature). */
    OMI_AUTOMATION?: string
    /** '1' forces the auto-updater to run against dev-app-update.yml even in an
     *  unpackaged build (local update testing only). */
    OMI_UPDATER_DEV?: string
  }
}
