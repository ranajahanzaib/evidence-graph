FROM rust:1.99.1-slim AS build
WORKDIR /workspace
COPY Cargo.toml Cargo.lock ./
COPY apps/api/Cargo.toml ./apps/api/Cargo.toml
COPY apps/api/src ./apps/api/src
COPY database/migrations ./database/migrations
RUN cargo build --locked --release -p evidencegraph-api

FROM rust:1.99.1-slim
WORKDIR /app
COPY --from=build /workspace/target/release/evidencegraph-api /app/evidencegraph-api
EXPOSE 8080
CMD ["/app/evidencegraph-api"]
