.PHONY: setup dev api migrate ingest profile publish atlas lint typecheck test format build clean compose-up compose-indexed compose-semantic compose-down

setup:
	 pnpm install --frozen-lockfile
	 uv sync --project pipelines --locked
	 cargo build --locked --workspace

dev:
	 pnpm preview

api:
	 set -a; [ ! -f .env ] || . ./.env; set +a; cargo run --locked -p evidencegraph-api

migrate:
	 set -a; [ ! -f .env ] || . ./.env; set +a; EVIDENCEGRAPH_MIGRATE_ONLY=1 cargo run --locked -p evidencegraph-api

ingest:
	 @test -n "$(QUERY)" || { echo 'Set QUERY="your OpenAlex search"'; exit 2; }
	 set -a; [ ! -f .env ] || . ./.env; set +a; uv run --project pipelines evidencegraph-pipeline openalex-search --query "$(QUERY)" $(ARGS)

profile:
	 @test -n "$(PROFILE)" || { echo 'Set PROFILE=path/to/profile.toml'; exit 2; }
	 set -a; [ ! -f .env ] || . ./.env; set +a; uv run --project pipelines evidencegraph-pipeline openalex-profile --profile "$(PROFILE)" --output "$(or $(OUTPUT),data/raw/openalex-profile)" $(if $(EXTEND_FROM),--extend-from "$(EXTEND_FROM)",)

publish:
	 @test -n "$(INPUT)" || { echo 'Set INPUT=path/to/acquisition'; exit 2; }
	 set -a; [ ! -f .env ] || . ./.env; set +a; uv run --project pipelines evidencegraph-pipeline publish-openalex --input "$(INPUT)"

atlas: migrate
	 @test -n "$(RELEASE_ID)" || { echo 'Set RELEASE_ID=published dataset release ID'; exit 2; }
	 set -a; [ ! -f .env ] || . ./.env; set +a; uv run --project pipelines evidencegraph-pipeline project-semantic-atlas --release-id "$(RELEASE_ID)" $(if $(EMBEDDING_SPACE_ID),--embedding-space-id "$(EMBEDDING_SPACE_ID)",) $(if $(MAX_POINTS),--max-points "$(MAX_POINTS)",) $(if $(SEED),--seed "$(SEED)",)

lint:
	 pnpm --filter web lint
	 cargo clippy --locked --workspace --all-targets -- -D warnings
	 uv run --project pipelines ruff check pipelines/src pipelines/tests

typecheck:
	 pnpm --filter web exec tsc --noEmit

test:
	 pnpm --filter web lint
	 pnpm --filter web exec tsc --noEmit
	 cargo test --locked --workspace
	 uv run --project pipelines pytest

format:
	 pnpm exec prettier --write 'apps/web/src/**/*.{ts,tsx,css}'
	 cargo fmt --all
	 uv run --project pipelines ruff format pipelines/src pipelines/tests

build:
	 pnpm --filter web build
	 cargo build --locked --workspace --release

compose-up:
	 docker compose up --build web

compose-indexed:
	 EVIDENCEGRAPH_API_URL=http://api:8080 docker compose --profile indexed up --build

compose-semantic:
	 EVIDENCEGRAPH_API_URL=http://api:8080 docker compose --profile indexed --profile semantic up --build

compose-down:
	 docker compose down

clean:
	 rm -rf apps/web/.next apps/web/out target
