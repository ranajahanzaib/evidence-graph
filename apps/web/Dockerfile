FROM node:22.22.2-slim AS build
WORKDIR /workspace
RUN corepack enable && corepack prepare pnpm@10.6.3 --activate
COPY package.json pnpm-workspace.yaml pnpm-lock.yaml ./
COPY apps/web/package.json ./apps/web/package.json
RUN pnpm install --frozen-lockfile
COPY apps/web ./apps/web
RUN pnpm --filter web build

FROM node:22.22.2-slim
WORKDIR /workspace
RUN corepack enable && corepack prepare pnpm@10.6.3 --activate
COPY --from=build /workspace/package.json ./package.json
COPY --from=build /workspace/pnpm-workspace.yaml ./pnpm-workspace.yaml
COPY --from=build /workspace/pnpm-lock.yaml ./pnpm-lock.yaml
COPY --from=build /workspace/node_modules ./node_modules
COPY --from=build /workspace/apps/web ./apps/web
ENV NODE_ENV=production
EXPOSE 3000
CMD ["pnpm", "--filter", "web", "exec", "next", "start", "--hostname", "0.0.0.0"]
