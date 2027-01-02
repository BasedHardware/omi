'use server';
import envConfig from '@/src/constants/envConfig';
import { fetchShared, sharedApiUrl } from '@/src/lib/shared-api-url.mjs';

export interface SharedTaskData {
  sender_name: string;
  tasks: { description: string; due_at: string | null }[];
  count: number;
}

export default async function getSharedTasks(
  token: string,
): Promise<SharedTaskData | 'locked' | undefined> {
  return fetchShared(
    sharedApiUrl(envConfig.API_URL, 'v1', 'action-items', 'shared', token),
    'locked',
  );
}
