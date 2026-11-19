FROM node:22-alpine AS build
WORKDIR /app
COPY package*.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build && cp -r .next/static .next/standalone/.next/ && (cp -r public .next/standalone/ 2>/dev/null || true) && cp server-launch.mjs .next/standalone/

FROM node:22-alpine
WORKDIR /app
COPY --from=build --chown=10001:10001 /app/.next/standalone ./
USER 10001
ENV HOSTNAME=0.0.0.0 PORT=3000 NODE_ENV=production
CMD ["node", "server-launch.mjs"]
