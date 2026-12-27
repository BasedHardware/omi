'use server';
import envConfig from '@/src/constants/envConfig';
import { Memory } from '@/src/types/memory.types';
import { fetchShared, sharedApiUrl } from '@/src/lib/shared-api-url.mjs';

export default async function getSharedMemory(id: string): Promise<Memory | undefined> {
  return fetchShared(
    sharedApiUrl(envConfig.API_URL, 'v1', 'conversations', id, 'shared'),
  );
}
