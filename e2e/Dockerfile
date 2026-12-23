# The e2e service of .preview/compose.yaml: Playwright and its Chromium, plus these tests. Keep the tag in step with
# @playwright/test in package.json (the browser must match it).
FROM mcr.microsoft.com/playwright:v1.63.0-noble
WORKDIR /e2e
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund && chown -R pwuser:pwuser /e2e
COPY --chown=pwuser:pwuser playwright.config.ts ./
COPY --chown=pwuser:pwuser tests ./tests
USER pwuser
CMD ["npx", "playwright", "test"]
