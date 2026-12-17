# Build context: web/admin. Reuses the lockfile, with no analytics SDK or keys.
FROM mirror.gcr.io/library/node:22-alpine@sha256:83d923b3c7447fd998cbada9d918d67f64efc7375a104f4ce681f0e8cd496400 AS builder
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY lib/qualified-activity.ts lib/posthog-sampling.ts lib/wall-mcp.ts lib/wall-capture-sql.ts lib/wall-rollup-extract.ts ./lib/
COPY jobs/omi-tv-rollup/ ./jobs/omi-tv-rollup/
RUN npx tsc -p jobs/omi-tv-rollup/tsconfig.json
RUN npm prune --omit=dev

FROM mirror.gcr.io/library/node:22-alpine@sha256:83d923b3c7447fd998cbada9d918d67f64efc7375a104f4ce681f0e8cd496400
WORKDIR /app
ENV NODE_ENV=production
COPY --from=builder --chown=node:node /app/node_modules ./node_modules
COPY --from=builder --chown=node:node /app/.rollup-build ./
USER node
ENTRYPOINT ["node", "jobs/omi-tv-rollup/entry.js"]
