FROM python:3.12-alpine@sha256:c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89
RUN apk add --no-cache chromium nodejs npm
WORKDIR /opt/browser
RUN npm install --ignore-scripts --no-audit --no-fund puppeteer-core@24.31.0
ENV HOME=/workspace TMPDIR=/workspace
USER 65534:65534
COPY reader.cjs /opt/browser/reader.cjs
