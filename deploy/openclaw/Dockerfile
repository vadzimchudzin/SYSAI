# OpenClaw for Сияй: the Railway wrapper at a pinned commit, with its token hole closed (patch.mjs).
FROM node:26-bookworm AS upstream
RUN git clone -q https://github.com/arjunkomath/openclaw-railway-template /up \
  && git -C /up checkout -q f0f6ceb46f5c19232c00f42b787d15bbd5ed6079
COPY patch.mjs /patch.mjs
RUN node /patch.mjs /up/src/server.js

FROM node:26-bookworm

RUN apt-get update \
  && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    git \
    gosu \
    procps \
    python3 \
    tini \
    build-essential \
    zip \
    unzip \
  && rm -rf /var/lib/apt/lists/*

RUN npm install -g \
    --allow-scripts=openclaw \
    openclaw@2026.12.18 \
  && node --version | grep -Eq '^v26\.' \
  && openclaw --version | grep -Eq '^OpenClaw 2026\.12\.18( |$)'
RUN npm install -g clawhub@latest

WORKDIR /app

COPY --from=upstream /up/package.json /up/pnpm-lock.yaml ./
RUN npm install -g pnpm@11.24.0 \
  && pnpm install --frozen-lockfile --prod

COPY --from=upstream /up/src ./src
COPY --from=upstream --chmod=755 /up/entrypoint.sh ./entrypoint.sh
COPY configure-siyai.mjs ./configure-siyai.mjs
RUN sed -i 's#^exec gosu openclaw node src/server.js#gosu openclaw node configure-siyai.mjs || true\nexec gosu openclaw node src/server.js#' entrypoint.sh \
  && grep -q configure-siyai entrypoint.sh

RUN useradd -m -s /bin/bash openclaw \
  && chown -R openclaw:openclaw /app \
  && mkdir -p /data && chown openclaw:openclaw /data \
  && mkdir -p /home/linuxbrew/.linuxbrew && chown -R openclaw:openclaw /home/linuxbrew

USER openclaw
RUN NONINTERACTIVE=1 /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"

ENV PATH="/home/linuxbrew/.linuxbrew/bin:/home/linuxbrew/.linuxbrew/sbin:${PATH}"
ENV HOMEBREW_PREFIX="/home/linuxbrew/.linuxbrew"
ENV HOMEBREW_CELLAR="/home/linuxbrew/.linuxbrew/Cellar"
ENV HOMEBREW_REPOSITORY="/home/linuxbrew/.linuxbrew/Homebrew"

ENV PORT=8080
ENV OPENCLAW_ENTRY=/usr/local/lib/node_modules/openclaw/dist/entry.js
ENV OPENCLAW_SUPERVISOR_MODE=external
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD curl -f http://localhost:8080/setup/healthz || exit 1

USER root
ENTRYPOINT ["tini", "--", "./entrypoint.sh"]
