import { afterAll, beforeAll, describe, expect, it } from 'vitest';

import { dayKeyOf } from '@/lib/localDay';
import { computeInsights } from '@/workers/insights.worker';
import type { Memory } from '@/types/conversation';

function memory(createdAt: Date, id: string): Memory {
  return {
    id,
    content: `memory ${id}`,
    created_at: createdAt.toISOString(),
    category: 'core',
    tags: [],
  } as unknown as Memory;
}

function hoursOfDay(day: Date): Date[] {
  return Array.from(
    { length: 24 },
    (_, hour) => new Date(day.getFullYear(), day.getMonth(), day.getDate(), hour, 30),
  );
}

describe('insights day buckets', () => {
  // Pinned here so the keys are checked against a real offset rather than the
  // runner's, which is UTC in CI where a UTC key and a local key agree.
  const hostTimezone = process.env.TZ;
  beforeAll(() => {
    process.env.TZ = 'America/Los_Angeles';
  });
  afterAll(() => {
    process.env.TZ = hostTimezone;
  });

  it('puts every memory of a local day in that day of the activity calendar', () => {
    const today = new Date();
    const memories = hoursOfDay(today).map((at, index) => memory(at, `m-${index}`));

    const { activityCalendar } = computeInsights(memories);
    const todayCell = activityCalendar.find((day) => day.date === dayKeyOf(today));

    expect(todayCell?.count).toBe(24);
    expect(activityCalendar.at(-1)?.date).toBe(dayKeyOf(today));
  });

  it('counts a streak from the local day, not the UTC one', () => {
    const today = new Date();
    const lateToday = new Date(
      today.getFullYear(),
      today.getMonth(),
      today.getDate(),
      23,
      30,
    );
    const lateYesterday = new Date(
      today.getFullYear(),
      today.getMonth(),
      today.getDate() - 1,
      23,
      30,
    );

    const { summary } = computeInsights([
      memory(lateToday, 'm-1'),
      memory(lateYesterday, 'm-2'),
    ]);

    expect(summary?.currentStreak).toBe(2);
  });
});

function tagged(tag: string, daysAgo: number, count: number): Memory[] {
  const at = new Date();
  at.setDate(at.getDate() - daysAgo);
  return Array.from(
    { length: count },
    (_, index) =>
      ({ ...memory(at, `${tag}-${daysAgo}-${index}`), tags: [tag] } as unknown as Memory),
  );
}

describe('insights tags', () => {
  it('lists a topic that was not mentioned at all this month as fading', () => {
    const { fadingTags } = computeInsights([
      ...tagged('guitar', 45, 4),
      ...tagged('tea', 1, 1),
    ]);
    expect(fadingTags.map((tag) => tag.tag)).toEqual(['guitar']);
    expect(fadingTags[0]).toMatchObject({ recentCount: 0, priorCount: 4, change: -100 });
  });

  it.each([
    ['startup', 'work'],
    ['friends', 'social'],
    ['team meeting', 'work'],
    ['work_trip', 'work'],
    ['ai', 'learning'],
  ])('puts %s in %s', (tag, category) => {
    const { lifeBalance } = computeInsights(tagged(tag, 1, 1));
    expect(lifeBalance.find((row) => row.rawCount > 0)?.category).toBe(category);
  });

  it.each(['email', 'smart', 'personal', 'homework'])('leaves %s out', (tag) => {
    const { lifeBalance } = computeInsights(tagged(tag, 1, 1));
    expect(lifeBalance.every((row) => row.rawCount === 0)).toBe(true);
  });
});
