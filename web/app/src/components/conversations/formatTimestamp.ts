export function formatTimestamp(
  seconds: number,
  style: 'minutes' | 'hours' = 'minutes',
): string {
  const total = Math.max(0, Math.floor(seconds));
  const minutes = Math.floor(total / 60);
  const secs = String(total % 60).padStart(2, '0');
  if (style === 'hours' && minutes >= 60) {
    return `${Math.floor(minutes / 60)}:${String(minutes % 60).padStart(2, '0')}:${secs}`;
  }
  return `${minutes}:${secs}`;
}
