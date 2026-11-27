use std::{env, net::SocketAddr, time::Duration};

use axum::{
    Json, Router,
    extract::{Path, Query, State},
    http::{HeaderValue, Method, StatusCode},
    response::{IntoResponse, Response},
    routing::get,
};
use serde::{Deserialize, Serialize};
use sqlx::{FromRow, PgPool, postgres::PgPoolOptions, types::Json as SqlJson};
use tower_http::{
    compression::CompressionLayer, cors::CorsLayer, timeout::TimeoutLayer, trace::TraceLayer,
};
use tracing::{error, info, warn};

#[derive(Clone)]
struct AppState {
    pool: Option<PgPool>,
}

#[derive(Serialize)]
struct HealthResponse {
    status: &'static str,
    service: &'static str,
}

#[derive(Serialize)]
struct ReadyResponse {
    ready: bool,
    database: &'static str,
}

#[derive(Deserialize)]
struct SearchParams {
    q: String,
    limit: Option<i64>,
}

#[derive(Deserialize)]
struct RelationshipParams {
    direction: String,
    limit: Option<i64>,
    offset: Option<i64>,
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq)]
#[serde(rename_all = "lowercase")]
enum RelationshipDirection {
    References,
    Citations,
}

fn validate_relationship_params(
    params: RelationshipParams,
) -> Result<(RelationshipDirection, i64, i64), &'static str> {
    let direction = match params.direction.as_str() {
        "references" => RelationshipDirection::References,
        "citations" => RelationshipDirection::Citations,
        _ => return Err("Direction must be either references or citations."),
    };
    let limit = params.limit.unwrap_or(24);
    if !(1..=50).contains(&limit) {
        return Err("Result limit must be between 1 and 50.");
    }
    let offset = params.offset.unwrap_or(0);
    if !(0..=10_000).contains(&offset) {
        return Err("Offset must be between 0 and 10000.");
    }
    Ok((direction, limit, offset))
}

fn validate_search(params: SearchParams) -> Result<(String, i64), &'static str> {
    let query = params.q.trim();
    if !(2..=240).contains(&query.chars().count()) {
        return Err("Search text must be between 2 and 240 characters.");
    }
    let limit = params.limit.unwrap_or(24);
    if !(1..=50).contains(&limit) {
        return Err("Result limit must be between 1 and 50.");
    }
    Ok((query.to_owned(), limit))
}

#[derive(FromRow)]
struct WorkRow {
    id: String,
    source_id: Option<String>,
    doi: Option<String>,
    title: String,
    publication_year: Option<i32>,
    work_type: Option<String>,
    provider_cited_by_count: Option<i64>,
    authors: SqlJson<Vec<String>>,
    topics: SqlJson<Vec<String>>,
    venue: Option<String>,
    open_access: Option<bool>,
    is_retracted: Option<bool>,
    referenced_works: SqlJson<Vec<String>>,
    abstract_text: Option<String>,
}

#[derive(Serialize)]
struct WorkResponse {
    id: String,
    #[serde(rename = "sourceId")]
    source_id: Option<String>,
    doi: Option<String>,
    title: String,
    year: Option<i32>,
    #[serde(rename = "type")]
    work_type: Option<String>,
    #[serde(rename = "providerCitedByCount")]
    provider_cited_by_count: Option<i64>,
    authors: Vec<String>,
    #[serde(rename = "authorEntities")]
    author_entities: Vec<AuthorEntity>,
    topics: Vec<String>,
    venue: Option<String>,
    #[serde(rename = "openAccess")]
    open_access: Option<bool>,
    retracted: Option<bool>,
    #[serde(rename = "referencedWorks")]
    referenced_works: Vec<String>,
    #[serde(rename = "abstract")]
    abstract_text: Option<String>,
}

#[derive(Serialize)]
struct AuthorEntity {
    id: Option<String>,
    name: String,
}

#[derive(Serialize)]
struct SearchResponse {
    source: &'static str,
    #[serde(rename = "retrievedAt")]
    retrieved_at: String,
    #[serde(rename = "datasetReleaseId")]
    dataset_release_id: Option<String>,
    total: Option<i64>,
    works: Vec<WorkResponse>,
}

#[derive(Serialize)]
struct RelationshipResponse {
    source: &'static str,
    #[serde(rename = "retrievedAt")]
    retrieved_at: String,
    #[serde(rename = "datasetReleaseId")]
    dataset_release_id: Option<String>,
    total: i64,
    works: Vec<WorkResponse>,
}

#[derive(Serialize)]
struct ApiError {
    error: String,
}

async fn health() -> Json<HealthResponse> {
    Json(HealthResponse {
        status: "ok",
        service: "evidencegraph-api",
    })
}

async fn ready(State(state): State<AppState>) -> Response {
    let Some(pool) = state.pool else {
        return (
            StatusCode::SERVICE_UNAVAILABLE,
            Json(ReadyResponse {
                ready: false,
                database: "not configured",
            }),
        )
            .into_response();
    };

    match sqlx::query_scalar::<_, i32>("SELECT 1")
        .fetch_one(&pool)
        .await
    {
        Ok(_) => (
            StatusCode::OK,
            Json(ReadyResponse {
                ready: true,
                database: "connected",
            }),
        )
            .into_response(),
        Err(error) => {
            warn!(%error, "database readiness check failed");
            (
                StatusCode::SERVICE_UNAVAILABLE,
                Json(ReadyResponse {
                    ready: false,
                    database: "unavailable",
                }),
            )
                .into_response()
        }
    }
}

async fn search(State(state): State<AppState>, Query(params): Query<SearchParams>) -> Response {
    let (query, limit) = match validate_search(params) {
        Ok(values) => values,
        Err(error) => {
            return (
                StatusCode::BAD_REQUEST,
                Json(ApiError {
                    error: error.to_owned(),
                }),
            )
                .into_response();
        }
    };
    let Some(pool) = state.pool else {
        return (
            StatusCode::SERVICE_UNAVAILABLE,
            Json(ApiError {
                error: "The research database is not connected. Search is unavailable until a dataset release is loaded.".to_owned(),
            }),
        )
            .into_response();
    };

    let total = sqlx::query_scalar::<_, i64>(
        "SELECT count(*) FROM works w WHERE w.search_document @@ plainto_tsquery('simple', $1)",
    )
    .bind(&query)
    .fetch_one(&pool)
    .await;
    let total = match total {
        Ok(total) => Some(total),
        Err(error) => {
            error!(%error, "work search count failed");
            return (
                StatusCode::INTERNAL_SERVER_ERROR,
                Json(ApiError {
                    error: "The indexed search could not be completed.".to_owned(),
                }),
            )
                .into_response();
        }
    };

    let dataset_release_id = sqlx::query_scalar::<_, String>(
        "SELECT id FROM dataset_releases WHERE published_at IS NOT NULL ORDER BY published_at DESC LIMIT 1",
    )
    .fetch_optional(&pool)
    .await;
    let dataset_release_id = match dataset_release_id {
        Ok(release_id) => release_id,
        Err(error) => {
            error!(%error, "dataset release lookup failed");
            return (
                StatusCode::INTERNAL_SERVER_ERROR,
                Json(ApiError {
                    error: "The indexed search could not be completed.".to_owned(),
                }),
            )
                .into_response();
        }
    };

    let result = sqlx::query_as::<_, WorkRow>(
        r#"
        SELECT w.id,
               (SELECT wi.identifier_value FROM work_identifiers wi
                WHERE wi.work_id = w.id AND wi.provider = 'OpenAlex' AND wi.identifier_type = 'work'
                ORDER BY wi.retrieved_at DESC LIMIT 1) AS source_id,
               w.doi, w.title, w.publication_year, w.work_type,
               w.provider_cited_by_count, w.authors, w.topics, w.venue,
               w.open_access, w.is_retracted,
               COALESCE((
                   SELECT jsonb_agg(c.cited_work_id ORDER BY c.cited_work_id)
                   FROM citations c
                   WHERE c.citing_work_id = w.id
               ), '[]'::jsonb) AS referenced_works,
               w.abstract_text
        FROM works w
        WHERE w.search_document @@ plainto_tsquery('simple', $1)
        ORDER BY ts_rank(w.search_document, plainto_tsquery('simple', $1)) DESC,
                 w.publication_year DESC NULLS LAST, w.id
        LIMIT $2
        "#,
    )
    .bind(&query)
    .bind(limit)
    .fetch_all(&pool)
    .await;

    match result {
        Ok(rows) => {
            let works = rows
                .into_iter()
                .map(|row| WorkResponse {
                    id: row.id,
                    source_id: row.source_id,
                    doi: row.doi,
                    title: row.title,
                    year: row.publication_year,
                    work_type: row.work_type,
                    provider_cited_by_count: row.provider_cited_by_count,
                    authors: row.authors.0.clone(),
                    author_entities: row
                        .authors
                        .0
                        .iter()
                        .map(|name| AuthorEntity {
                            id: None,
                            name: name.clone(),
                        })
                        .collect(),
                    topics: row.topics.0,
                    venue: row.venue,
                    open_access: row.open_access,
                    retracted: row.is_retracted,
                    referenced_works: row.referenced_works.0,
                    abstract_text: row.abstract_text,
                })
                .collect();
            Json(SearchResponse {
                source: "EvidenceGraph indexed release",
                retrieved_at: chrono::Utc::now().to_rfc3339(),
                dataset_release_id,
                total,
                works,
            })
            .into_response()
        }
        Err(error) => {
            error!(%error, "work search failed");
            (
                StatusCode::INTERNAL_SERVER_ERROR,
                Json(ApiError {
                    error: "The indexed search could not be completed.".to_owned(),
                }),
            )
                .into_response()
        }
    }
}

async fn relationships(
    State(state): State<AppState>,
    Path(work_id): Path<String>,
    Query(params): Query<RelationshipParams>,
) -> Response {
    let (direction, limit, offset) = match validate_relationship_params(params) {
        Ok(values) => values,
        Err(message) => {
            return (
                StatusCode::BAD_REQUEST,
                Json(ApiError {
                    error: message.to_owned(),
                }),
            )
                .into_response();
        }
    };
    let Some(pool) = state.pool else {
        return (
            StatusCode::SERVICE_UNAVAILABLE,
            Json(ApiError {
                error: "The research database is not connected. Relationship expansion is unavailable until a dataset release is loaded.".to_owned(),
            }),
        )
            .into_response();
    };

    let resolved_id = sqlx::query_scalar::<_, String>(
        "SELECT id FROM works WHERE id = $1 UNION ALL SELECT work_id FROM work_identifiers WHERE identifier_value = $1 ORDER BY 1 LIMIT 1",
    )
    .bind(&work_id)
    .fetch_optional(&pool)
    .await;
    let resolved_id = match resolved_id {
        Ok(Some(id)) => id,
        Ok(None) => {
            return (
                StatusCode::NOT_FOUND,
                Json(ApiError {
                    error: "The selected work is not present in this indexed release.".to_owned(),
                }),
            )
                .into_response();
        }
        Err(error) => {
            error!(%error, "work identifier resolution failed");
            return (
                StatusCode::INTERNAL_SERVER_ERROR,
                Json(ApiError {
                    error: "The indexed relationships could not be loaded.".to_owned(),
                }),
            )
                .into_response();
        }
    };

    let (count_sql, related_sql) = match direction {
        RelationshipDirection::References => (
            "SELECT count(*) FROM citations WHERE citing_work_id = $1",
            r#"SELECT cited_work_id FROM citations WHERE citing_work_id = $1
               ORDER BY cited_work_id LIMIT $2 OFFSET $3"#,
        ),
        RelationshipDirection::Citations => (
            "SELECT count(*) FROM citations WHERE cited_work_id = $1",
            r#"SELECT citing_work_id FROM citations WHERE cited_work_id = $1
               ORDER BY citing_work_id LIMIT $2 OFFSET $3"#,
        ),
    };
    let total = match sqlx::query_scalar::<_, i64>(count_sql)
        .bind(&resolved_id)
        .fetch_one(&pool)
        .await
    {
        Ok(total) => total,
        Err(error) => {
            error!(%error, "relationship count failed");
            return (
                StatusCode::INTERNAL_SERVER_ERROR,
                Json(ApiError {
                    error: "The indexed relationships could not be loaded.".to_owned(),
                }),
            )
                .into_response();
        }
    };
    let neighbor_ids = match sqlx::query_scalar::<_, String>(related_sql)
        .bind(&resolved_id)
        .bind(limit)
        .bind(offset)
        .fetch_all(&pool)
        .await
    {
        Ok(ids) => ids,
        Err(error) => {
            error!(%error, "relationship lookup failed");
            return (
                StatusCode::INTERNAL_SERVER_ERROR,
                Json(ApiError {
                    error: "The indexed relationships could not be loaded.".to_owned(),
                }),
            )
                .into_response();
        }
    };
    let dataset_release_id = match sqlx::query_scalar::<_, String>(
        "SELECT id FROM dataset_releases WHERE published_at IS NOT NULL ORDER BY published_at DESC LIMIT 1",
    )
    .fetch_optional(&pool)
    .await
    {
        Ok(id) => id,
        Err(error) => {
            error!(%error, "dataset release lookup failed");
            return (
                StatusCode::INTERNAL_SERVER_ERROR,
                Json(ApiError {
                    error: "The indexed relationships could not be loaded.".to_owned(),
                }),
            )
                .into_response();
        }
    };
    let rows = if neighbor_ids.is_empty() {
        Vec::new()
    } else {
        match sqlx::query_as::<_, WorkRow>(
            r#"
            SELECT w.id,
                   (SELECT wi.identifier_value FROM work_identifiers wi
                    WHERE wi.work_id = w.id AND wi.provider = 'OpenAlex' AND wi.identifier_type = 'work'
                    ORDER BY wi.retrieved_at DESC LIMIT 1) AS source_id,
                   w.doi, w.title, w.publication_year, w.work_type,
                   w.provider_cited_by_count, w.authors, w.topics, w.venue,
                   w.open_access, w.is_retracted,
                   COALESCE((
                       SELECT jsonb_agg(c.cited_work_id ORDER BY c.cited_work_id)
                       FROM citations c WHERE c.citing_work_id = w.id
                   ), '[]'::jsonb) AS referenced_works,
                   w.abstract_text
            FROM works w
            WHERE w.id = ANY($1::text[])
            ORDER BY array_position($1::text[], w.id)
            "#,
        )
        .bind(&neighbor_ids)
        .fetch_all(&pool)
        .await
        {
            Ok(rows) => rows,
            Err(error) => {
                error!(%error, "related work lookup failed");
                return (
                    StatusCode::INTERNAL_SERVER_ERROR,
                    Json(ApiError {
                        error: "The indexed relationships could not be loaded.".to_owned(),
                    }),
                )
                    .into_response();
            }
        }
    };

    let works = rows
        .into_iter()
        .map(|row| WorkResponse {
            id: row.id,
            source_id: row.source_id,
            doi: row.doi,
            title: row.title,
            year: row.publication_year,
            work_type: row.work_type,
            provider_cited_by_count: row.provider_cited_by_count,
            authors: row.authors.0.clone(),
            author_entities: row
                .authors
                .0
                .iter()
                .map(|name| AuthorEntity {
                    id: None,
                    name: name.clone(),
                })
                .collect(),
            topics: row.topics.0,
            venue: row.venue,
            open_access: row.open_access,
            retracted: row.is_retracted,
            referenced_works: row.referenced_works.0,
            abstract_text: row.abstract_text,
        })
        .collect();
    Json(RelationshipResponse {
        source: "EvidenceGraph indexed release",
        retrieved_at: chrono::Utc::now().to_rfc3339(),
        dataset_release_id,
        total,
        works,
    })
    .into_response()
}

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let _ = dotenvy::dotenv();
    tracing_subscriber::fmt()
        .json()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| "evidencegraph_api=info,tower_http=info".into()),
        )
        .init();

    let pool = match env::var("DATABASE_URL") {
        Ok(database_url) => {
            let connected = PgPoolOptions::new()
                .max_connections(12)
                .acquire_timeout(Duration::from_secs(5))
                .connect(&database_url)
                .await;
            match connected {
                Ok(pool) => {
                    sqlx::migrate!("../../database/migrations")
                        .run(&pool)
                        .await?;
                    info!("database migrations applied");
                    Some(pool)
                }
                Err(error) => {
                    warn!(%error, "database unavailable; API will start in degraded mode");
                    None
                }
            }
        }
        Err(_) => {
            warn!("DATABASE_URL is not configured; API will start in degraded mode");
            None
        }
    };
    if env::var("EVIDENCEGRAPH_MIGRATE_ONLY").is_ok_and(|value| value == "1") {
        if pool.is_none() {
            return Err("EVIDENCEGRAPH_MIGRATE_ONLY requires a reachable DATABASE_URL".into());
        }
        info!("database migration command completed");
        return Ok(());
    }

    let allowed_origin =
        env::var("WEB_ORIGIN").unwrap_or_else(|_| "http://localhost:3000".to_owned());
    let allowed_origin = HeaderValue::from_str(&allowed_origin)?;
    let cors = CorsLayer::new()
        .allow_origin(allowed_origin)
        .allow_methods([Method::GET])
        .allow_headers([axum::http::header::ACCEPT, axum::http::header::CONTENT_TYPE]);
    let app = Router::new()
        .route("/health", get(health))
        .route("/ready", get(ready))
        .route("/api/v1/search", get(search))
        .route("/api/v1/works/{work_id}/relationships", get(relationships))
        .with_state(AppState { pool })
        .layer(TimeoutLayer::with_status_code(
            StatusCode::REQUEST_TIMEOUT,
            Duration::from_secs(12),
        ))
        .layer(CompressionLayer::new())
        .layer(cors)
        .layer(TraceLayer::new_for_http());

    let address: SocketAddr = format!(
        "0.0.0.0:{}",
        env::var("PORT").unwrap_or_else(|_| "8080".to_owned())
    )
    .parse()?;
    let listener = tokio::net::TcpListener::bind(address).await?;
    info!(%address, "EvidenceGraph API listening");
    axum::serve(listener, app)
        .with_graceful_shutdown(async {
            let _ = tokio::signal::ctrl_c().await;
            info!("shutdown signal received");
        })
        .await?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::{
        RelationshipDirection, RelationshipParams, SearchParams, validate_relationship_params,
        validate_search,
    };

    #[test]
    fn search_defaults_to_a_bounded_page() {
        assert_eq!(
            validate_search(SearchParams {
                q: " citation graph ".to_owned(),
                limit: None,
            }),
            Ok(("citation graph".to_owned(), 24)),
        );
    }

    #[test]
    fn search_rejects_short_query_and_unbounded_page() {
        assert_eq!(
            validate_search(SearchParams {
                q: "x".to_owned(),
                limit: Some(24),
            }),
            Err("Search text must be between 2 and 240 characters."),
        );
        assert_eq!(
            validate_search(SearchParams {
                q: "citation graph".to_owned(),
                limit: Some(51),
            }),
            Err("Result limit must be between 1 and 50."),
        );
    }

    #[test]
    fn relationship_expansion_accepts_only_known_directions_and_bounded_pages() {
        assert_eq!(
            validate_relationship_params(RelationshipParams {
                direction: "references".to_owned(),
                limit: None,
                offset: None,
            }),
            Ok((RelationshipDirection::References, 24, 0)),
        );
        assert!(
            validate_relationship_params(RelationshipParams {
                direction: "similarity".to_owned(),
                limit: Some(24),
                offset: None,
            })
            .is_err()
        );
        assert!(
            validate_relationship_params(RelationshipParams {
                direction: "citations".to_owned(),
                limit: Some(51),
                offset: None,
            })
            .is_err()
        );
        assert_eq!(
            validate_relationship_params(RelationshipParams {
                direction: "citations".to_owned(),
                limit: Some(50),
                offset: Some(10_000),
            }),
            Ok((RelationshipDirection::Citations, 50, 10_000)),
        );
        assert!(
            validate_relationship_params(RelationshipParams {
                direction: "citations".to_owned(),
                limit: Some(0),
                offset: Some(0),
            })
            .is_err()
        );
        assert!(
            validate_relationship_params(RelationshipParams {
                direction: "references".to_owned(),
                limit: Some(24),
                offset: Some(-1),
            })
            .is_err()
        );
        assert!(
            validate_relationship_params(RelationshipParams {
                direction: "references".to_owned(),
                limit: Some(24),
                offset: Some(10_001),
            })
            .is_err()
        );
    }
}
