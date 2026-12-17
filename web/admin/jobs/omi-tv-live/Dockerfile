# Build context: web/admin. Reuses the lockfile; no BigQuery, PostHog or vendor keys.
FROM mirror.gcr.io/library/node:22-alpine@sha256:83d923b3c7447fd998cbada9d918d67f64efc7375a104f4ce681f0e8cd496400 AS builder
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY lib/wall-live.ts lib/omi-tv-live-rates.json ./lib/
COPY jobs/omi-tv-live/ ./jobs/omi-tv-live/
RUN npx tsc -p jobs/omi-tv-live/tsconfig.json
RUN npm prune --omit=dev

FROM mirror.gcr.io/library/node:22-alpine@sha256:83d923b3c7447fd998cbada9d918d67f64efc7375a104f4ce681f0e8cd496400
WORKDIR /app
ENV NODE_ENV=production
COPY --from=builder --chown=node:node /app/node_modules ./node_modules
COPY --from=builder --chown=node:node /app/.live-build ./
USER node
ENTRYPOINT ["node", "jobs/omi-tv-live/entry.js"]
