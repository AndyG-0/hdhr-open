# Base images are pinned by digest (the tag stays for readability); Dependabot's
# `docker` ecosystem for /frontend proposes the new digest when the tag moves.
FROM node:22-alpine@sha256:83d923b3c7447fd998cbada9d918d67f64efc7375a104f4ce681f0e8cd496400 AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build

FROM node:22-alpine@sha256:83d923b3c7447fd998cbada9d918d67f64efc7375a104f4ce681f0e8cd496400
WORKDIR /app
ENV NODE_ENV=production
ENV PORT=3000
# Declared in src/env.ts as a runtime (not static) variable, so this is
# resolved from the container's environment at request time rather than
# inlined into the client bundle at build time — it must be the address the
# *browser* can reach the backend at (e.g. the Pi's LAN IP), not an
# in-compose service name like "backend". Override with `-e` / compose
# `environment:` per deployment; no rebuild needed, and frontend/backend can
# run on different hosts.
ENV PUBLIC_API_BASE_URL=http://localhost:8000

# adapter-node's build/ output only contains app code — it externalizes real
# npm packages (marked, dompurify, mpegts.js, svelte-i18n, ...) as bare
# imports rather than bundling them, expecting node_modules to resolve them
# at runtime. Without this install, the server 500s on first request with
# ERR_MODULE_NOT_FOUND for whichever such package the current route hits
# first.
COPY package.json package-lock.json ./
RUN npm ci --omit=dev
COPY --from=build /app/build ./build

# node:22-alpine already ships an unprivileged "node" user (uid 1000) —
# use it instead of running the server as root.
RUN chown -R node:node /app
USER node

EXPOSE 3000

CMD ["node", "build/index.js"]
