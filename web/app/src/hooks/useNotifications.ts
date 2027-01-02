'use client';

import { useState, useEffect, useCallback, useRef } from 'react';
import { useRouter } from '@tschk/moonshine-next/navigation';
import type {
  OmiNotification,
  NotificationType,
  NotificationPermissionStatus,
} from '@/types/notification';
import {
  requestNotificationPermission,
  getCurrentFCMToken,
  onForegroundMessage,
  getNotificationPermission,
} from '@/lib/firebase';
import { registerFCMToken } from '@/lib/api';
import { cacheSession, getCacheOwner } from '@/lib/cache';
import {
  loadNotifications,
  saveNotifications as storeNotifications,
} from '@/lib/notificationStorage';
import { showPageNotification } from '@/lib/pageNotifications';
import {
  registeredPushToken,
  releaseOtherPushToken,
  storePushToken,
} from '@/lib/pushToken';
import type { MessagePayload } from 'firebase/messaging';

// Constants
const MAX_NOTIFICATIONS = 100;

/**
 * Convert FCM payload to OmiNotification
 */
export function payloadToNotification(payload: MessagePayload): OmiNotification {
  const data = payload.data || {};
  const notification = payload.notification || {};

  return {
    id: data.notification_id || `notif-${Date.now()}`,
    type: (data.notification_type as NotificationType) || 'announcement',
    title: notification.title || data.title || 'Omi',
    body: notification.body || data.body || data.text || data.description || '',
    timestamp: new Date().toISOString(),
    read: false,
    navigate_to: data.navigate_to,
    data,
  };
}

/**
 * Get the route for a notification based on its type and navigate_to value
 */
function getNotificationRoute(notification: OmiNotification): string {
  const navigateTo = notification.navigate_to;

  if (!navigateTo) return '/';

  // Handle different notification types and their routes
  if (navigateTo.startsWith('/tasks')) {
    const taskId = navigateTo.split('/').pop();
    return taskId ? `/tasks?highlight=${taskId}` : '/tasks';
  }

  // Recaps merged into Timeline: a recap is a tile in the day it summarises.
  if (navigateTo.startsWith('/daily-summary')) {
    const recapId = navigateTo.split('/').pop();
    return recapId ? `/conversations?recap=${recapId}` : '/conversations';
  }

  if (navigateTo.startsWith('/recaps')) {
    const recapId = navigateTo.split('/').pop();
    return recapId ? `/conversations?recap=${recapId}` : '/conversations';
  }

  if (navigateTo.startsWith('/conversations')) {
    return navigateTo.replace('/conversations', '/conversations');
  }

  if (navigateTo.startsWith('/apps')) {
    const appId = navigateTo.split('/').pop();
    return appId ? `/apps?id=${appId}` : '/apps';
  }

  // Handle /chat/{app_id} routes - use query param for capability-aware routing
  // MainLayout's ChatAppRouter will check if app has chat capability:
  // - If yes: open chat panel with that app
  // - If no: open notification center (notification-only apps like Bitcoin)
  if (navigateTo.startsWith('/chat/')) {
    const appId = navigateTo.split('/').pop();
    return appId ? `/home?chatApp=${appId}` : '/home';
  }

  return navigateTo;
}

export interface UseNotificationsReturn {
  // State
  notifications: OmiNotification[];
  unreadCount: number;
  permission: NotificationPermissionStatus;
  isSupported: boolean;
  isLoading: boolean;
  fcmToken: string | null;

  // Actions
  requestPermission: () => Promise<boolean>;
  markAsRead: (notificationId: string) => void;
  markAllAsRead: () => void;
  clearNotification: (notificationId: string) => void;
  clearAllNotifications: () => void;

  // Navigation
  navigateToNotification: (notification: OmiNotification) => void;

  // Debug - send a test notification to verify UI works
  sendTestNotification: () => void;
}

/**
 * Hook for managing notifications
 */
export function useNotifications(): UseNotificationsReturn {
  const router = useRouter();
  const [notifications, setNotifications] = useState<OmiNotification[]>([]);
  const [permission, setPermission] = useState<NotificationPermissionStatus>('default');
  const [isSupported, setIsSupported] = useState(false);
  const [isLoading, setIsLoading] = useState(true);
  const [fcmToken, setFcmToken] = useState<string | null>(null);
  const unsubscribeRef = useRef<(() => void) | null>(null);
  const isMountedRef = useRef(true);
  // Saves belong to the sign-in that mounted this hook
  const [isCurrentSession] = useState(cacheSession);
  const saveNotifications = useCallback(
    (items: OmiNotification[]) => {
      if (isCurrentSession()) storeNotifications(items);
    },
    [isCurrentSession],
  );

  // Calculate unread count
  const unreadCount = notifications.filter((n) => !n.read).length;

  // Handle foreground message (defined before useEffect that uses it)
  const handleForegroundMessage = useCallback(
    (payload: MessagePayload) => {
      if (!isCurrentSession()) return;
      const notification = payloadToNotification(payload);

      setNotifications((prev) => {
        const updated = [notification, ...prev].slice(0, MAX_NOTIFICATIONS);
        saveNotifications(updated);
        return updated;
      });

      // Show browser notification for foreground messages
      if (Notification.permission === 'granted') {
        const browserNotif = showPageNotification(notification.title, {
          body: notification.body,
          icon: '/logo.png',
          tag: notification.id,
        });

        browserNotif.onclick = () => {
          window.focus();
          const route = getNotificationRoute(notification);
          router.push(route);
          browserNotif.close();
        };
      }
    },
    [router, saveNotifications, isCurrentSession],
  );

  // Register this browser's push token for the signed-in account
  const registerPushToken = useCallback(
    async (requestToken: () => Promise<string | null>): Promise<string | null> => {
      const owner = getCacheOwner();
      if (!owner || !isCurrentSession()) return null;
      await releaseOtherPushToken(owner);
      const token = await requestToken();
      if (!token || !isCurrentSession()) return null;
      if (token !== registeredPushToken(owner)) {
        storePushToken(owner, null);
        try {
          await registerFCMToken(token);
          if (isCurrentSession()) storePushToken(owner, token);
        } catch (error) {
          console.error('Failed to register FCM token:', error);
        }
      }
      return token;
    },
    [isCurrentSession],
  );

  const subscribeToMessages = useCallback(async () => {
    if (!isMountedRef.current) return;
    // One handler at a time, or a message would be shown twice
    unsubscribeRef.current?.();
    unsubscribeRef.current = null;
    const unsubscribe = await onForegroundMessage(handleForegroundMessage);
    if (!unsubscribe) return;
    if (isMountedRef.current) unsubscribeRef.current = unsubscribe;
    else unsubscribe();
  }, [handleForegroundMessage]);

  // Initialize on mount
  useEffect(() => {
    isMountedRef.current = true;

    async function init() {
      setIsLoading(true);

      // Load stored notifications
      const stored = loadNotifications();
      setNotifications(stored);

      // Check basic browser support (without triggering Firebase initialization)
      const hasNotificationSupport =
        typeof window !== 'undefined' &&
        'Notification' in window &&
        'serviceWorker' in navigator;
      setIsSupported(hasNotificationSupport);

      // Get current permission status
      const perm = getNotificationPermission();
      setPermission(perm);

      // Only try to get token if permission already granted
      // This will initialize the service worker and messaging
      if (perm === 'granted' && hasNotificationSupport) {
        try {
          const token = await registerPushToken(getCurrentFCMToken);

          if (token) {
            setFcmToken(token);
            await subscribeToMessages();
          }
        } catch (error) {
          console.error('Failed to initialize FCM:', error);
        }
      }

      setIsLoading(false);
    }

    init();

    return () => {
      isMountedRef.current = false;
      unsubscribeRef.current?.();
      unsubscribeRef.current = null;
    };
  }, [registerPushToken, subscribeToMessages]);

  // Request notification permission
  const requestPermissionHandler = useCallback(async (): Promise<boolean> => {
    if (!isSupported) return false;

    setIsLoading(true);

    try {
      const token = await registerPushToken(requestNotificationPermission);

      if (token) {
        setFcmToken(token);
        setPermission('granted');
        await subscribeToMessages();

        setIsLoading(false);
        return true;
      } else {
        // Permission was denied
        setPermission(getNotificationPermission());
        setIsLoading(false);
        return false;
      }
    } catch (error) {
      console.error('Failed to request notification permission:', error);
      setIsLoading(false);
      return false;
    }
  }, [isSupported, registerPushToken, subscribeToMessages]);

  // Mark notification as read
  const markAsRead = useCallback(
    (notificationId: string) => {
      setNotifications((prev) => {
        const updated = prev.map((n) =>
          n.id === notificationId ? { ...n, read: true } : n,
        );
        saveNotifications(updated);
        return updated;
      });
    },
    [saveNotifications],
  );

  // Mark all as read
  const markAllAsRead = useCallback(() => {
    setNotifications((prev) => {
      const updated = prev.map((n) => ({ ...n, read: true }));
      saveNotifications(updated);
      return updated;
    });
  }, [saveNotifications]);

  // Clear a notification
  const clearNotification = useCallback(
    (notificationId: string) => {
      setNotifications((prev) => {
        const updated = prev.filter((n) => n.id !== notificationId);
        saveNotifications(updated);
        return updated;
      });
    },
    [saveNotifications],
  );

  // Clear all notifications
  const clearAllNotifications = useCallback(() => {
    setNotifications([]);
    saveNotifications([]);
  }, [saveNotifications]);

  // Navigate to notification
  const navigateToNotification = useCallback(
    (notification: OmiNotification) => {
      markAsRead(notification.id);
      const route = getNotificationRoute(notification);
      router.push(route);
    },
    [router, markAsRead],
  );

  // Send a test notification (for debugging)
  const sendTestNotification = useCallback(() => {
    const testNotification: OmiNotification = {
      id: `test-${Date.now()}`,
      type: 'announcement',
      title: 'Test Notification',
      body: 'This is a test notification to verify the UI is working correctly.',
      timestamp: new Date().toISOString(),
      read: false,
    };

    setNotifications((prev) => {
      const updated = [testNotification, ...prev].slice(0, MAX_NOTIFICATIONS);
      saveNotifications(updated);
      return updated;
    });

    // Also show a browser notification
    if (Notification.permission === 'granted') {
      const browserNotif = showPageNotification(testNotification.title, {
        body: testNotification.body,
        icon: '/logo.png',
        tag: testNotification.id,
      });

      browserNotif.onclick = () => {
        window.focus();
        browserNotif.close();
      };
    }
  }, [saveNotifications]);

  return {
    notifications,
    unreadCount,
    permission,
    isSupported,
    isLoading,
    fcmToken,
    requestPermission: requestPermissionHandler,
    markAsRead,
    markAllAsRead,
    clearNotification,
    clearAllNotifications,
    navigateToNotification,
    sendTestNotification,
  };
}
