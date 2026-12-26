/**
 * System notifications this page has shown. The service worker cannot list them,
 * and the hook that shows them remounts on every navigation.
 */
const shown = new Set<Notification>();

export function showPageNotification(
  title: string,
  options: NotificationOptions,
): Notification {
  const notification = new Notification(title, options);
  shown.add(notification);
  notification.onclose = () => shown.delete(notification);
  return notification;
}

/** Close them all: they belong to a sign-in that has ended. */
export function closePageNotifications(): void {
  shown.forEach((notification) => notification.close());
  shown.clear();
}
