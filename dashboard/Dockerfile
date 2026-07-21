# --- build ------------------------------------------------------------------
FROM node:22-alpine AS build

WORKDIR /app

# Lockfile-first so the dependency layer caches across source edits.
COPY package.json package-lock.json* ./
RUN npm ci

COPY . .

# Vite inlines env at build time, so the gateway URL is baked into the bundle.
# It defaults to localhost because the browser resolves it, not the container.
ARG VITE_GATEWAY_URL=http://localhost:8006
ENV VITE_GATEWAY_URL=$VITE_GATEWAY_URL
RUN npm run build

# --- serve ------------------------------------------------------------------
FROM nginx:1.27-alpine

COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html

EXPOSE 80
