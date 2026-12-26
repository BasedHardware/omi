import { initializeApp, getApps } from 'firebase/app';
import { firebaseAuthDomain } from './firebaseAuthDomain';
import {
  getAuth,
  GoogleAuthProvider,
  OAuthProvider,
  signInWithPopup,
  signInWithRedirect,
  getRedirectResult,
  signOut,
  onAuthStateChanged,
  User,
  AuthProvider as FirebaseAuthProvider,
} from 'firebase/auth';
import {
  deleteToken,
  getMessaging,
  getToken,
  onMessage,
  isSupported,
  Messaging,
  MessagePayload,
} from 'firebase/messaging';

// Firebase configuration from environment variables
const firebaseConfig = {
  apiKey: process.env.NEXT_PUBLIC_FIREBASE_API_KEY,
  authDomain: firebaseAuthDomain(
    process.env.NEXT_PUBLIC_FIREBASE_AUTH_DOMAIN,
    typeof window === 'undefined' ? '' : window.location.hostname,
  ),
  projectId: process.env.NEXT_PUBLIC_FIREBASE_PROJECT_ID,
  storageBucket: process.env.NEXT_PUBLIC_FIREBASE_STORAGE_BUCKET,
  messagingSenderId: process.env.NEXT_PUBLIC_FIREBASE_MESSAGING_SENDER_ID,
  appId: process.env.NEXT_PUBLIC_FIREBASE_APP_ID,
  measurementId: process.env.NEXT_PUBLIC_FIREBASE_MEASUREMENT_ID,
};

export const isFirebaseAuthConfigured =
  Boolean(
    firebaseConfig.apiKey &&
      firebaseConfig.authDomain &&
      firebaseConfig.projectId &&
      firebaseConfig.storageBucket &&
      firebaseConfig.messagingSenderId &&
      firebaseConfig.appId,
  ) &&
  firebaseConfig.apiKey !== 'preview' &&
  firebaseConfig.authDomain !== 'preview.local';

// Initialize Firebase (prevent multiple initializations)
const app =
  typeof window === 'undefined' || !isFirebaseAuthConfigured
    ? null
    : getApps().length === 0
    ? initializeApp(firebaseConfig)
    : getApps()[0];

// Initialize Firebase Auth
export const auth = app ? getAuth(app) : (null as unknown as ReturnType<typeof getAuth>);

// Google Auth Provider
const googleProvider = new GoogleAuthProvider();
googleProvider.setCustomParameters({
  prompt: 'select_account',
});

// Apple Auth Provider
const appleProvider = new OAuthProvider('apple.com');
appleProvider.addScope('email');
appleProvider.addScope('name');

/**
 * Phones cannot do popups. iOS Safari and Android Chrome open the popup in a
 * separate window that the user has to leave the page to complete, and the
 * sign-in SDK reports that as `auth/popup-closed-by-user` — the same code it
 * uses when someone really does close the window. Mobile sign-in is therefore a
 * full-page redirect, which comes back through `completeRedirectSignIn`.
 *
 * iPadOS reports itself as a Mac, so a device that cannot hover and points
 * coarsely is treated as mobile too.
 */
export function requiresRedirectSignIn(): boolean {
  if (typeof window === 'undefined') return false;
  if (/Android|iPhone|iPad|iPod|IEMobile|Opera Mini|Mobile/i.test(navigator.userAgent)) {
    return true;
  }
  return window.matchMedia?.('(hover: none) and (pointer: coarse)').matches ?? false;
}

async function signInWithProvider(
  provider: FirebaseAuthProvider,
  name: 'Google' | 'Apple',
): Promise<User | null> {
  try {
    if (!isFirebaseAuthConfigured) {
      throw Object.assign(new Error('Firebase sign-in is not configured'), {
        code: 'auth/configuration-not-found',
      });
    }
    if (!app) throw new Error('Firebase auth is only available in a browser');
    if (requiresRedirectSignIn()) {
      // Navigates away; the session is picked up by `completeRedirectSignIn`
      // when the provider sends the user back to this page.
      await signInWithRedirect(auth, provider);
      return null;
    }
    const result = await signInWithPopup(auth, provider);
    return result.user;
  } catch (error) {
    console.error(`${name} sign-in error:`, error);
    throw error;
  }
}

/**
 * Sign in with Google
 */
export const signInWithGoogle = async (): Promise<User | null> =>
  signInWithProvider(googleProvider, 'Google');

/**
 * Sign in with Apple
 */
export const signInWithApple = async (): Promise<User | null> =>
  signInWithProvider(appleProvider, 'Apple');

/**
 * Read the result of a redirect sign-in. Resolves with the user when this page
 * load is the tail of a redirect, and with null on any other load. Rejects with
 * the provider's error, which is the only report a cancelled or refused
 * redirect sign-in ever produces.
 */
export const completeRedirectSignIn = async (): Promise<User | null> => {
  if (!app) return null;
  const result = await getRedirectResult(auth);
  return result?.user ?? null;
};

/**
 * Sign out the current user
 */
export const signOutUser = async (): Promise<void> => {
  try {
    if (!app) return;
    await signOut(auth);
  } catch (error) {
    console.error('Sign out error:', error);
    throw error;
  }
};

/**
 * Get the current user's ID token for API calls
 * Always call this fresh before API requests (don't cache)
 */
export const getIdToken = async (ownerId?: string | null): Promise<string | null> => {
  const user = auth.currentUser;
  if (!user || (ownerId && user.uid !== ownerId)) return null;

  try {
    // Force refresh if token is expired
    const token = await user.getIdToken();
    return token;
  } catch (error) {
    console.error('Get ID token error:', error);
    return null;
  }
};

/**
 * Subscribe to auth state changes
 */
export const onAuthStateChange = (callback: (user: User | null) => void) => {
  // No Firebase app means no session can exist, and that is an answer the
  // subscriber is owed. Returning a bare unsubscribe emits nothing, so
  // `AuthProvider` never leaves `loading`, `ProtectedRoute` renders its
  // spinner forever, and the local preview build (`apiKey=preview`) boots to a
  // blank page instead of the login screen it ships a message for.
  if (!app) {
    queueMicrotask(() => callback(null));
    return () => {};
  }
  return onAuthStateChanged(auth, callback);
};

// ============================================
// Firebase Cloud Messaging (FCM) for Push Notifications
// ============================================

// VAPID key for web push
const VAPID_KEY = process.env.NEXT_PUBLIC_FIREBASE_VAPID_KEY;

// Cached messaging instance
let messagingInstance: Messaging | null = null;

/**
 * Check if the browser supports Firebase Cloud Messaging
 */
export const isMessagingSupported = async (): Promise<boolean> => {
  if (typeof window === 'undefined') return false;

  try {
    return await isSupported();
  } catch {
    return false;
  }
};

/**
 * Get the Firebase Messaging instance (lazy initialization)
 * Returns null if messaging is not supported
 */
export const getMessagingInstance = async (): Promise<Messaging | null> => {
  if (typeof window === 'undefined') return null;

  if (messagingInstance) return messagingInstance;

  const supported = await isMessagingSupported();
  if (!supported) {
    console.warn('Firebase Messaging is not supported in this browser');
    return null;
  }

  try {
    if (!app) return null;
    messagingInstance = getMessaging(app);
    return messagingInstance;
  } catch (error) {
    console.error('Failed to initialize Firebase Messaging:', error);
    return null;
  }
};

/**
 * Register the service worker for FCM and wait for it to be active
 */
const registerServiceWorker = async (): Promise<ServiceWorkerRegistration | null> => {
  if (typeof window === 'undefined' || !('serviceWorker' in navigator)) {
    return null;
  }

  try {
    const registration = await navigator.serviceWorker.register(
      '/firebase-messaging-sw.js',
    );

    // Wait for the service worker to be active
    const installingWorker = registration.installing;
    if (installingWorker) {
      await new Promise<void>((resolve) => {
        const handler = (e: Event) => {
          if ((e.target as ServiceWorker).state === 'activated') {
            installingWorker.removeEventListener('statechange', handler);
            resolve();
          }
        };
        installingWorker.addEventListener('statechange', handler);
      });
    } else {
      const waitingWorker = registration.waiting;
      if (waitingWorker) {
        await new Promise<void>((resolve) => {
          const handler = (e: Event) => {
            if ((e.target as ServiceWorker).state === 'activated') {
              waitingWorker.removeEventListener('statechange', handler);
              resolve();
            }
          };
          waitingWorker.addEventListener('statechange', handler);
        });
      }
    }

    // Also ensure the service worker is ready
    await navigator.serviceWorker.ready;

    return registration;
  } catch (error) {
    console.error('Service Worker registration failed:', error);
    return null;
  }
};

/**
 * Request notification permission and get FCM token
 * @returns The FCM token if permission granted, null otherwise
 */
export const requestNotificationPermission = async (): Promise<string | null> => {
  if (typeof window === 'undefined') return null;

  // Check if notifications are supported
  if (!('Notification' in window)) {
    console.warn('This browser does not support notifications');
    return null;
  }

  // Check if service workers are supported
  if (!('serviceWorker' in navigator)) {
    console.warn('Service workers are not supported');
    return null;
  }

  // Register service worker FIRST (before calling getMessaging)
  const swRegistration = await registerServiceWorker();
  if (!swRegistration) return null;

  // Request permission
  const permission = await Notification.requestPermission();
  if (permission !== 'granted') {
    return null;
  }

  // Now get messaging instance (after SW is registered)
  const messaging = await getMessagingInstance();
  if (!messaging) return null;

  // Get FCM token
  try {
    const token = await getToken(messaging, {
      vapidKey: VAPID_KEY,
      serviceWorkerRegistration: swRegistration,
    });

    if (token) {
      return token;
    } else {
      return null;
    }
  } catch (error) {
    console.error('Failed to get FCM token:', error);
    return null;
  }
};

/**
 * Get the current FCM token without requesting permission
 * Useful for checking if we already have a valid token
 */
export const getCurrentFCMToken = async (): Promise<string | null> => {
  if (typeof window === 'undefined') return null;

  // Check current permission status
  if (Notification.permission !== 'granted') {
    return null;
  }

  // Check if service workers are supported
  if (!('serviceWorker' in navigator)) {
    return null;
  }

  // Register service worker FIRST
  const swRegistration = await registerServiceWorker();
  if (!swRegistration) return null;

  // Then get messaging instance
  const messaging = await getMessagingInstance();
  if (!messaging) return null;

  try {
    const token = await getToken(messaging, {
      vapidKey: VAPID_KEY,
      serviceWorkerRegistration: swRegistration,
    });
    return token || null;
  } catch (error) {
    console.error('Failed to get current FCM token:', error);
    return null;
  }
};

/**
 * End this browser's push subscription, close the notifications it has shown and
 * delete its token. Without the subscription nothing sent to the token is
 * delivered, so a token that could not be deleted does not fail the call; the next
 * getToken replaces it.
 */
export const deleteFCMToken = async (): Promise<void> => {
  const registration = await navigator.serviceWorker?.getRegistration();
  const closeShown = async () => {
    const shown = await registration?.getNotifications?.().catch(() => []);
    shown?.forEach((notification) => notification.close());
  };
  await closeShown();
  try {
    await (await registration?.pushManager?.getSubscription())?.unsubscribe();
    // Asked again, because unsubscribe() also answers false when another tab was first
    if (await registration?.pushManager?.getSubscription()) {
      throw new Error('Push subscription is still active');
    }
  } finally {
    await closeShown(); // what a push added meanwhile
  }
  try {
    const messaging = await getMessagingInstance();
    if (messaging) await deleteToken(messaging);
  } catch (error) {
    console.warn('Failed to delete FCM token:', error);
  }
};

/**
 * Subscribe to foreground messages
 * These are messages received while the app is in focus
 * @param callback Function to call when a message is received
 * @returns Unsubscribe function
 */
export const onForegroundMessage = async (
  callback: (payload: MessagePayload) => void,
): Promise<(() => void) | null> => {
  const messaging = await getMessagingInstance();
  if (!messaging) {
    return null;
  }

  return onMessage(messaging, (payload) => {
    callback(payload);
  });
};

/**
 * Get the current notification permission status
 */
export const getNotificationPermission = (): NotificationPermission | 'unsupported' => {
  if (typeof window === 'undefined' || !('Notification' in window)) {
    return 'unsupported';
  }
  return Notification.permission;
};

export default app;
