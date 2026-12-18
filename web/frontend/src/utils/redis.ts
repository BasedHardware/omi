import { createClient } from 'redis';

import { buildRedisClientOptions } from '@/src/lib/redis-options.mjs';

const redisClient = createClient(buildRedisClientOptions());

redisClient.on('error', (err) => console.error('Redis Client Error', err));

const connectRedis = async () => {
  await redisClient.connect();
};

connectRedis().catch(console.error);

export default redisClient;
