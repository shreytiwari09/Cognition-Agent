/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_URL?: string
  readonly VITE_EXTENSION_ZIP_URL?: string
  readonly VITE_FIREBASE_API_KEY: string
  readonly VITE_FIREBASE_AUTH_DOMAIN: string
  readonly VITE_FIREBASE_PROJECT_ID: string
  readonly VITE_FIREBASE_STORAGE_BUCKET: string
  readonly VITE_FIREBASE_MESSAGING_SENDER_ID: string
  readonly VITE_FIREBASE_APP_ID: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}

// Dev-only preview mode (src/dev/mock.ts) publishes a fake signed-in profile here.
// `var` (not let/const) is what makes the name a property of globalThis
// eslint-disable-next-line no-var
declare var __MEETINGOS_MOCK_PROFILE__: import('./types').UserProfile | undefined
