import { useEffect, useMemo, useState } from 'react';
import { getConversation } from '@/lib/api';
import type { LocationPin } from '@/types/recap';

interface ConversationInfo {
  title: string;
  emoji: string;
}

// Parse time string to comparable value (handles both full datetime and time-only strings)
function parseTimeValue(timeString: string): number {
  if (!timeString) return 0;

  // Try parsing as full date/time first
  const date = new Date(timeString);
  if (!isNaN(date.getTime())) {
    return date.getTime();
  }

  // Try parsing as time-only string (e.g., "14:30" or "14:30:00")
  const timeMatch = timeString.match(/^(\d{1,2}):(\d{2})(?::(\d{2}))?$/);
  if (timeMatch) {
    const [, hours, minutes, seconds = '0'] = timeMatch;
    // Convert to seconds since midnight for comparison
    return (
      parseInt(hours, 10) * 3600 + parseInt(minutes, 10) * 60 + parseInt(seconds, 10)
    );
  }

  return 0;
}

/** Format a location's time in 12-hour AM/PM form, or return it as is if it can't be parsed. */
export function formatLocationTime(timeString: string): string {
  if (!timeString) return '';

  // Try parsing as full date/time first
  let date = new Date(timeString);

  // If invalid, try parsing as time-only string (e.g., "14:30" or "14:30:00")
  if (isNaN(date.getTime())) {
    const timeMatch = timeString.match(/^(\d{1,2}):(\d{2})(?::(\d{2}))?$/);
    if (timeMatch) {
      const [, hours, minutes] = timeMatch;
      date = new Date();
      date.setHours(parseInt(hours, 10), parseInt(minutes, 10), 0, 0);
    } else {
      return timeString; // Fallback to raw string
    }
  }

  return date.toLocaleTimeString('en-US', {
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  });
}

/** A recap's locations in time order, with the titles of the conversations held there. */
export function useJourneyLocations(locations: LocationPin[], loadTitles = true) {
  const [conversationCache, setConversationCache] = useState<
    Record<string, ConversationInfo>
  >({});
  const [loading, setLoading] = useState(true);

  // Sort locations by time (memoized to avoid infinite re-renders)
  const sortedLocations = useMemo(() => {
    return [...locations].sort((a, b) => parseTimeValue(a.time) - parseTimeValue(b.time));
  }, [locations]);

  // Fetch conversation details
  useEffect(() => {
    if (!loadTitles) return;

    const fetchConversations = async () => {
      const uniqueIds = [
        ...new Set(
          sortedLocations
            .map((loc) => loc.conversation_id)
            .filter((id): id is string => !!id),
        ),
      ];

      if (uniqueIds.length === 0) {
        setLoading(false);
        return;
      }

      const results = await Promise.all(
        uniqueIds.map(async (id) => {
          try {
            const conv = await getConversation(id);
            return { id, title: conv.structured.title, emoji: conv.structured.emoji };
          } catch {
            return null;
          }
        }),
      );

      const cache: Record<string, ConversationInfo> = {};
      results.forEach((r) => {
        if (r) cache[r.id] = { title: r.title ?? '', emoji: r.emoji ?? '' };
      });
      setConversationCache(cache);
      setLoading(false);
    };

    fetchConversations();
  }, [sortedLocations, loadTitles]);

  const getLocationDisplay = (loc: LocationPin): ConversationInfo =>
    (loc.conversation_id && conversationCache[loc.conversation_id]) || {
      title: loc.address,
      emoji: '📍',
    };

  return { sortedLocations, loading, getLocationDisplay };
}
