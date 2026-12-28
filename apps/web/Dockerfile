FROM node:22-alpine AS dependencies
WORKDIR /workspace
COPY package.json package-lock.json ./
COPY apps/web/package.json apps/web/package.json
RUN npm ci

# Inherit npm's workspace layout, including any dependencies hoisted to the root.
FROM dependencies AS builder
ARG NEXT_PUBLIC_API_URL=http://localhost:8000/api/v1
ARG CLOUDWAY_STRICT_CSP=0
ARG NEXT_PUBLIC_REGISTRATION_OPEN=1
ENV NEXT_PUBLIC_API_URL=$NEXT_PUBLIC_API_URL
ENV CLOUDWAY_STRICT_CSP=$CLOUDWAY_STRICT_CSP
ENV NEXT_PUBLIC_REGISTRATION_OPEN=$NEXT_PUBLIC_REGISTRATION_OPEN
COPY apps/web ./apps/web
RUN npm run build --workspace=@multi/web

FROM node:22-alpine AS runner
ENV NODE_ENV=production
ENV HOSTNAME=0.0.0.0
WORKDIR /app
RUN addgroup --system nodejs && adduser --system --ingroup nodejs nextjs
COPY --from=builder --chown=nextjs:nodejs /workspace/apps/web/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /workspace/apps/web/.next/static ./apps/web/.next/static
USER nextjs
EXPOSE 3000
CMD ["node", "apps/web/server.js"]
