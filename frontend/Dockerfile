FROM node:24.4.1-bookworm-slim@sha256:36ae19f59c91f3303c7a648f07493fe14c4bd91320ac8d898416327bacf1bbfa
WORKDIR /workspace/frontend
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
EXPOSE 5173
CMD ["sh", "-c", "npm ci --offline --no-audit --no-fund && npm run dev -- --host 0.0.0.0"]
