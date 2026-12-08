use std::{
    collections::HashMap,
    env,
    net::{IpAddr, SocketAddr},
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};

use axum::{
    Json, Router,
    extract::{
        ConnectInfo, Path, Query, Request, State,
        rejection::{PathRejection, QueryRejection},
    },
    http::{HeaderValue, Method, StatusCode},
    middleware::{self, Next},
    response::{IntoResponse, Response},
    routing::get,
};
use serde::{Deserialize, Serialize};
use sqlx::{FromRow, PgPool, postgres::PgPoolOptions, types::Json as SqlJson};
use tower_http::{
    compression::CompressionLayer, cors::CorsLayer, limit::RequestBodyLimitLayer,
    timeout::TimeoutLayer, trace::TraceLayer,
};
use tracing::{error, info, warn};

#[derive(Clone)]
struct AppState {
    pool: Option<PgPool>,
    rate_limits: Arc<Mutex<HashMap<IpAddr, RateBucket>>>,
}

const RATE_LIMIT_REQUESTS: u32 = 120;
const RATE_LIMIT_WINDOW: Duration = Duration::from_secs(60);
const RATE_LIMIT_MAX_CLIENTS: usize = 10_000;
const MAX_WORK_ID_BYTES: usize = 256;

#[derive(Clone, Copy)]
struct RateBucket {
    started: Instant,
    requests: u32,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum RateDecision {
    Allowed,
    Limited,
    AtCapacity,
}

fn consume_rate_limit(
    buckets: &mut HashMap<IpAddr, RateBucket>,
    client_ip: IpAddr,
    now: Instant,
) -> RateDecision {
    buckets.retain(|_, bucket| now.duration_since(bucket.started) < RATE_LIMIT_WINDOW);
    if !buckets.contains_key(&client_ip) && buckets.len() >= RATE_LIMIT_MAX_CLIENTS {
        return RateDecision::AtCapacity;
    }
    let bucket = buckets.entry(client_ip).or_insert(RateBucket {
        started: now,
        requests: 0,
    });
    if bucket.requests >= RATE_LIMIT_REQUESTS {
        RateDecision::Limited
    } else {
        bucket.requests += 1;
        RateDecision::Allowed
    }
}

async fn rate_limit(request: Request, next: Next) -> Response {
    if request.uri().to_string().len() > 2_048 {
        return (
            StatusCode::URI_TOO_LONG,
            Json(ApiError {
                error: "Request URI exceeds the 2048-byte limit.".to_owned(),
            }),
        )
            .into_response();
    }
    let state = request
        .extensions()
        .get::<AppState>()
        .expect("rate limit state middleware is installed")
        .clone();
    let client_ip = request
        .extensions()
        .get::<ConnectInfo<SocketAddr>>()
        .map(|info| info.0.ip())
        .unwrap_or(IpAddr::V4(std::net::Ipv4Addr::LOCALHOST));
    let now = Instant::now();
    let decision = {
        let mut buckets = state
            .rate_limits
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        consume_rate_limit(&mut buckets, client_ip, now)
    };
    if decision == RateDecision::AtCapacity {
        return (
            StatusCode::SERVICE_UNAVAILABLE,
            [(axum::http::header::RETRY_AFTER, "60")],
            Json(ApiError {
                error: "The API is temporarily at capacity. Try again shortly.".to_owned(),
            }),
        )
            .into_response();
    }
    if decision == RateDecision::Limited {
        return (
            StatusCode::TOO_MANY_REQUESTS,
            [(axum::http::header::RETRY_AFTER, "60")],
            Json(ApiError {
                error: "Request limit exceeded. Try again in 60 seconds.".to_owned(),
            }),
        )
            .into_response();
    }
    next.run(request).await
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
    cursor: Option<String>,
}

#[derive(Clone, Copy, Debug, Deserialize, PartialEq)]
#[serde(rename_all = "lowercase")]
enum RelationshipDirection {
    References,
    Citations,
}

fn validate_relationship_params(
    params: RelationshipParams,
) -> Result<(RelationshipDirection, i64, i64, Option<String>), &'static str> {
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
    let cursor = params.cursor.map(|value| value.trim().to_owned());
    if cursor.as_ref().is_some_and(|value| {
        value.is_empty() || value.len() > MAX_WORK_ID_BYTES || value.chars().any(char::is_control)
    }) {
        return Err("Cursor must contain 1–256 bytes and no control characters.");
    }
    if cursor.is_some() && params.offset.is_some() {
        return Err("Cursor and offset cannot be used together.");
    }
    Ok((direction, limit, offset, cursor))
}

fn validate_work_id(work_id: String) -> Result<String, &'static str> {
    let normalized = work_id.trim();
    if normalized.is_empty() || normalized.len() > MAX_WORK_ID_BYTES {
        return Err("Work identifier must contain 1–256 bytes.");
    }
    if normalized.chars().any(char::is_control) {
        return Err("Work identifier contains unsupported characters.");
    }
    Ok(normalized.to_owned())
}

fn parse_allowed_origin(value: &str) -> Result<HeaderValue, Box<dyn std::error::Error>> {
    let parsed = url::Url::parse(value)?;
    if !matches!(parsed.scheme(), "http" | "https")
        || parsed.host_str().is_none()
        || parsed.username() != ""
        || parsed.password().is_some()
        || parsed.path() != "/"
        || parsed.query().is_some()
        || parsed.fragment().is_some()
        || value == "*"
    {
        return Err("WEB_ORIGIN must be one exact HTTP(S) origin without a path, query, credentials, or wildcard".into());
    }
    Ok(HeaderValue::from_str(
        parsed.origin().ascii_serialization().as_str(),
    )?)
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
    #[serde(rename = "nextCursor")]
    next_cursor: Option<String>,
}

#[derive(Deserialize)]
struct CitationContextParams {
    direction: String,
    limit: Option<i64>,
    offset: Option<i64>,
}

#[derive(Serialize, FromRow)]
struct CitationContext {
    citing_work_id: String,
    cited_work_id: String,
    provider: String,
    source_record_id: Option<String>,
    context_text: Option<String>,
    citation_intent: Option<String>,
    influential: Option<bool>,
    source_release: Option<String>,
    license_note: Option<String>,
    retrieved_at: chrono::DateTime<chrono::Utc>,
}

#[derive(Serialize)]
struct CitationContextResponse {
    source: &'static str,
    #[serde(rename = "retrievedAt")]
    retrieved_at: String,
    #[serde(rename = "datasetReleaseId")]
    dataset_release_id: Option<String>,
    total: i64,
    contexts: Vec<CitationContext>,
}

#[derive(Serialize, Deserialize, FromRow)]
struct CitationEvidenceSource {
    provider: String,
    source_release: String,
    source_record_id: Option<String>,
    influential: Option<bool>,
}

#[derive(Serialize, FromRow)]
struct CitationEvidenceEdge {
    citing_work_id: String,
    cited_work_id: String,
    evidence: SqlJson<Vec<CitationEvidenceSource>>,
}

#[derive(Serialize, FromRow)]
struct UnresolvedCitationReference {
    provider: String,
    external_identifier: String,
    source_release: String,
    reason: String,
    discovered_at: chrono::DateTime<chrono::Utc>,
}

#[derive(Serialize, FromRow)]
struct CitationSourceCoverage {
    release_id: String,
    source: String,
    source_release: Option<String>,
    retrieved_at: chrono::DateTime<chrono::Utc>,
    citation_edges: i64,
    unresolved_references: i64,
    report: SqlJson<serde_json::Value>,
}

#[derive(Serialize)]
struct CitationEvidenceResponse {
    source: &'static str,
    #[serde(rename = "retrievedAt")]
    retrieved_at: String,
    #[serde(rename = "datasetReleaseId")]
    dataset_release_id: Option<String>,
    #[serde(rename = "workId")]
    work_id: String,
    direction: &'static str,
    total: i64,
    edges: Vec<CitationEvidenceEdge>,
    #[serde(rename = "unresolvedTotal")]
    unresolved_total: Option<i64>,
    #[serde(rename = "unresolvedReferences")]
    unresolved_references: Vec<UnresolvedCitationReference>,
    #[serde(rename = "sourceCoverage")]
    source_coverage: Vec<CitationSourceCoverage>,
}

#[derive(Deserialize)]
struct ObservatoryParams {
    release_id: Option<String>,
}

#[derive(Serialize, FromRow, Clone)]
struct ObservatoryRelease {
    id: String,
    source: String,
    source_release: Option<String>,
    retrieved_at: chrono::DateTime<chrono::Utc>,
    published_at: Option<chrono::DateTime<chrono::Utc>>,
    manifest: SqlJson<serde_json::Value>,
}

#[derive(FromRow)]
struct ObservatoryCoverageRow {
    work_count: i64,
    doi: i64,
    abstract_text: i64,
    publication_year: i64,
    work_type: i64,
    venue: i64,
    authors: i64,
    topics: i64,
    open_access: i64,
    retracted: i64,
}

#[derive(FromRow)]
struct ObservatoryDimensionRow {
    value: String,
    work_count: i64,
    doi: i64,
    abstract_text: i64,
    publication_year: i64,
    venue: i64,
    authors: i64,
    topics: i64,
}

#[derive(FromRow)]
struct ObservatoryCountRow {
    label: String,
    count: i64,
}

#[derive(Serialize)]
struct ApiError {
    error: String,
}

async fn openapi() -> Response {
    match serde_json::from_str::<serde_json::Value>(include_str!("../../../docs/openapi.json")) {
        Ok(specification) => Json(specification).into_response(),
        Err(_) => StatusCode::INTERNAL_SERVER_ERROR.into_response(),
    }
}

async fn request_id(request: Request, next: Next) -> Response {
    let id = uuid::Uuid::new_v4().to_string();
    let mut response = next.run(request).await;
    if let Ok(value) = HeaderValue::from_str(&id) {
        response.headers_mut().insert("x-request-id", value);
    }
    response
}

async fn normalize_errors(request: Request, next: Next) -> Response {
    let response = next.run(request).await;
    let status = response.status();
    let is_json = response
        .headers()
        .get(axum::http::header::CONTENT_TYPE)
        .and_then(|value| value.to_str().ok())
        .is_some_and(|value| value.starts_with("application/json"));
    if !status.is_client_error() && !status.is_server_error() || is_json {
        return response;
    }

    let message = match status {
        StatusCode::REQUEST_TIMEOUT => "The request timed out.",
        StatusCode::PAYLOAD_TOO_LARGE => "Request body exceeds the configured size limit.",
        StatusCode::URI_TOO_LONG => "Request URI exceeds the configured size limit.",
        StatusCode::TOO_MANY_REQUESTS => "Request limit exceeded. Try again shortly.",
        StatusCode::NOT_FOUND => "The requested API route was not found.",
        StatusCode::METHOD_NOT_ALLOWED => "This API route does not support that method.",
        _ => "The request could not be completed.",
    };
    let mut normalized = api_error(status, message);
    for name in [
        axum::http::header::ACCESS_CONTROL_ALLOW_ORIGIN,
        axum::http::header::ACCESS_CONTROL_ALLOW_METHODS,
        axum::http::header::ACCESS_CONTROL_ALLOW_HEADERS,
        axum::http::header::VARY,
        axum::http::header::RETRY_AFTER,
    ] {
        if let Some(value) = response.headers().get(&name) {
            normalized.headers_mut().insert(name, value.clone());
        }
    }
    normalized
}

async fn health() -> Json<HealthResponse> {
    Json(HealthResponse {
        status: "ok",
        service: "evidencegraph-api",
    })
}

fn api_error(status: StatusCode, message: &str) -> Response {
    (
        status,
        Json(ApiError {
            error: message.to_owned(),
        }),
    )
        .into_response()
}

async fn not_found() -> Response {
    api_error(
        StatusCode::NOT_FOUND,
        "The requested API route was not found.",
    )
}

async fn method_not_allowed() -> Response {
    api_error(
        StatusCode::METHOD_NOT_ALLOWED,
        "This API route does not support that method.",
    )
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
        Err(_) => {
            warn!("database readiness check failed");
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

async fn search(
    State(state): State<AppState>,
    params: Result<Query<SearchParams>, QueryRejection>,
) -> Response {
    let Query(params) = match params {
        Ok(params) => params,
        Err(_) => return api_error(StatusCode::BAD_REQUEST, "Query parameters are malformed."),
    };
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
        Err(_) => {
            error!("work search count failed");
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
        Err(_) => {
            error!("dataset release lookup failed");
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
        Err(_) => {
            error!("work search failed");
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
    path: Result<Path<String>, PathRejection>,
    params: Result<Query<RelationshipParams>, QueryRejection>,
) -> Response {
    let Path(work_id) = match path {
        Ok(path) => path,
        Err(_) => return api_error(StatusCode::BAD_REQUEST, "Work identifier is malformed."),
    };
    let Query(params) = match params {
        Ok(params) => params,
        Err(_) => return api_error(StatusCode::BAD_REQUEST, "Query parameters are malformed."),
    };
    let work_id = match validate_work_id(work_id) {
        Ok(id) => id,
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
    let (direction, limit, offset, cursor) = match validate_relationship_params(params) {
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
        Err(_) => {
            error!("work identifier resolution failed");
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
               AND ($2::text IS NULL OR cited_work_id > $2)
               ORDER BY cited_work_id LIMIT $3 OFFSET $4"#,
        ),
        RelationshipDirection::Citations => (
            "SELECT count(*) FROM citations WHERE cited_work_id = $1",
            r#"SELECT citing_work_id FROM citations WHERE cited_work_id = $1
               AND ($2::text IS NULL OR citing_work_id > $2)
               ORDER BY citing_work_id LIMIT $3 OFFSET $4"#,
        ),
    };
    let total = match sqlx::query_scalar::<_, i64>(count_sql)
        .bind(&resolved_id)
        .fetch_one(&pool)
        .await
    {
        Ok(total) => total,
        Err(_) => {
            error!("relationship count failed");
            return (
                StatusCode::INTERNAL_SERVER_ERROR,
                Json(ApiError {
                    error: "The indexed relationships could not be loaded.".to_owned(),
                }),
            )
                .into_response();
        }
    };
    let mut neighbor_ids = match sqlx::query_scalar::<_, String>(related_sql)
        .bind(&resolved_id)
        .bind(cursor.as_deref())
        .bind(limit + 1)
        .bind(offset)
        .fetch_all(&pool)
        .await
    {
        Ok(ids) => ids,
        Err(_) => {
            error!("relationship lookup failed");
            return (
                StatusCode::INTERNAL_SERVER_ERROR,
                Json(ApiError {
                    error: "The indexed relationships could not be loaded.".to_owned(),
                }),
            )
                .into_response();
        }
    };
    let has_more = neighbor_ids.len() > limit as usize;
    if has_more {
        neighbor_ids.pop();
    }
    let next_cursor = if has_more {
        neighbor_ids.last().cloned()
    } else {
        None
    };

    let dataset_release_id = match sqlx::query_scalar::<_, String>(
        "SELECT id FROM dataset_releases WHERE published_at IS NOT NULL ORDER BY published_at DESC LIMIT 1",
    )
    .fetch_optional(&pool)
    .await
    {
        Ok(id) => id,
        Err(_) => {
            error!("dataset release lookup failed");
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
            Err(_) => {
                error!("related work lookup failed");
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
        next_cursor,
    })
    .into_response()
}

async fn citation_contexts(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
    params: Result<Query<CitationContextParams>, QueryRejection>,
) -> Response {
    let Path(work_id) = match path {
        Ok(path) => path,
        Err(_) => return api_error(StatusCode::BAD_REQUEST, "Work identifier is malformed."),
    };
    let Query(params) = match params {
        Ok(params) => params,
        Err(_) => return api_error(StatusCode::BAD_REQUEST, "Query parameters are malformed."),
    };
    let work_id = match validate_work_id(work_id) {
        Ok(id) => id,
        Err(message) => return api_error(StatusCode::BAD_REQUEST, message),
    };
    let (direction, limit, offset, _) = match validate_relationship_params(RelationshipParams {
        direction: params.direction,
        limit: params.limit,
        offset: params.offset,
        cursor: None,
    }) {
        Ok(values) => values,
        Err(message) => return api_error(StatusCode::BAD_REQUEST, message),
    };
    let Some(pool) = state.pool else {
        return api_error(
            StatusCode::SERVICE_UNAVAILABLE,
            "The research database is not connected. Citation contexts are unavailable until a dataset release is loaded.",
        );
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
            return api_error(
                StatusCode::NOT_FOUND,
                "The selected work is not present in this indexed release.",
            );
        }
        Err(_) => {
            error!("citation context work lookup failed");
            return api_error(
                StatusCode::INTERNAL_SERVER_ERROR,
                "Citation contexts could not be loaded.",
            );
        }
    };
    let direction = match direction {
        RelationshipDirection::References => "references",
        RelationshipDirection::Citations => "citations",
    };
    let total = sqlx::query_scalar::<_, i64>(
        "SELECT count(*) FROM citation_contexts WHERE display_permitted = true AND (($2 = 'references' AND citing_work_id = $1) OR ($2 = 'citations' AND cited_work_id = $1))",
    )
    .bind(&resolved_id)
    .bind(direction)
    .fetch_one(&pool)
    .await;
    let total = match total {
        Ok(total) => total,
        Err(_) => {
            error!("citation context count failed");
            return api_error(
                StatusCode::INTERNAL_SERVER_ERROR,
                "Citation contexts could not be loaded.",
            );
        }
    };
    let contexts = sqlx::query_as::<_, CitationContext>(
        "SELECT citing_work_id, cited_work_id, provider, source_record_id, context_text, citation_intent, influential, source_release, license_note, retrieved_at FROM citation_contexts WHERE display_permitted = true AND (($1 = 'references' AND citing_work_id = $2) OR ($1 = 'citations' AND cited_work_id = $2)) ORDER BY citing_work_id, cited_work_id, provider, source_release, id LIMIT $3 OFFSET $4",
    )
    .bind(direction)
    .bind(&resolved_id)
    .bind(limit)
    .bind(offset)
    .fetch_all(&pool)
    .await;
    let contexts = match contexts {
        Ok(contexts) => contexts,
        Err(_) => {
            error!("citation context lookup failed");
            return api_error(
                StatusCode::INTERNAL_SERVER_ERROR,
                "Citation contexts could not be loaded.",
            );
        }
    };
    let dataset_release_id = sqlx::query_scalar::<_, String>(
        "SELECT id FROM dataset_releases WHERE published_at IS NOT NULL ORDER BY published_at DESC LIMIT 1",
    )
    .fetch_optional(&pool)
    .await;
    let dataset_release_id = match dataset_release_id {
        Ok(id) => id,
        Err(_) => {
            error!("citation context release lookup failed");
            return api_error(
                StatusCode::INTERNAL_SERVER_ERROR,
                "Citation contexts could not be loaded.",
            );
        }
    };
    Json(CitationContextResponse {
        source: "EvidenceGraph indexed release",
        retrieved_at: chrono::Utc::now().to_rfc3339(),
        dataset_release_id,
        total,
        contexts,
    })
    .into_response()
}

async fn citation_evidence(
    State(state): State<AppState>,
    path: Result<Path<String>, PathRejection>,
    params: Result<Query<RelationshipParams>, QueryRejection>,
) -> Response {
    let Path(work_id) = match path {
        Ok(path) => path,
        Err(_) => return api_error(StatusCode::BAD_REQUEST, "Work identifier is malformed."),
    };
    let Query(params) = match params {
        Ok(params) => params,
        Err(_) => return api_error(StatusCode::BAD_REQUEST, "Query parameters are malformed."),
    };
    let work_id = match validate_work_id(work_id) {
        Ok(id) => id,
        Err(message) => return api_error(StatusCode::BAD_REQUEST, message),
    };
    if params.cursor.is_some() {
        return api_error(
            StatusCode::BAD_REQUEST,
            "Citation evidence uses offset pagination; cursor is not supported.",
        );
    }
    let (direction, limit, offset, _) = match validate_relationship_params(params) {
        Ok(values) => values,
        Err(message) => return api_error(StatusCode::BAD_REQUEST, message),
    };
    let Some(pool) = state.pool else {
        return api_error(
            StatusCode::SERVICE_UNAVAILABLE,
            "Citation evidence is unavailable until an indexed dataset release is loaded.",
        );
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
            return api_error(
                StatusCode::NOT_FOUND,
                "The selected work is not present in the indexed corpus.",
            );
        }
        Err(_) => {
            error!("citation evidence work lookup failed");
            return api_error(
                StatusCode::INTERNAL_SERVER_ERROR,
                "Citation evidence could not be loaded.",
            );
        }
    };
    let direction_name = match direction {
        RelationshipDirection::References => "references",
        RelationshipDirection::Citations => "citations",
    };
    let total = sqlx::query_scalar::<_, i64>(
        "SELECT count(*) FROM citations WHERE ($2 = 'references' AND citing_work_id = $1) OR ($2 = 'citations' AND cited_work_id = $1)",
    )
    .bind(&resolved_id)
    .bind(direction_name)
    .fetch_one(&pool)
    .await;
    let total = match total {
        Ok(total) => total,
        Err(_) => {
            error!("citation evidence edge count failed");
            return api_error(
                StatusCode::INTERNAL_SERVER_ERROR,
                "Citation evidence could not be loaded.",
            );
        }
    };
    let edges = sqlx::query_as::<_, CitationEvidenceEdge>(r#"
        SELECT c.citing_work_id, c.cited_work_id,
          COALESCE(jsonb_agg(jsonb_build_object('provider', cs.provider, 'source_release', cs.source_release,
            'source_record_id', cs.source_record_id, 'influential', cs.influential)
            ORDER BY cs.provider, cs.source_release) FILTER (WHERE cs.provider IS NOT NULL), '[]'::jsonb) AS evidence
        FROM citations c LEFT JOIN citation_sources cs
          ON cs.citing_work_id=c.citing_work_id AND cs.cited_work_id=c.cited_work_id
        WHERE ($1='references' AND c.citing_work_id=$2) OR ($1='citations' AND c.cited_work_id=$2)
        GROUP BY c.citing_work_id,c.cited_work_id
        ORDER BY c.citing_work_id,c.cited_work_id LIMIT $3 OFFSET $4
    "#)
    .bind(direction_name)
    .bind(&resolved_id)
    .bind(limit)
    .bind(offset)
    .fetch_all(&pool)
    .await;
    let edges = match edges {
        Ok(edges) => edges,
        Err(_) => {
            error!("citation evidence edge lookup failed");
            return api_error(
                StatusCode::INTERNAL_SERVER_ERROR,
                "Citation evidence could not be loaded.",
            );
        }
    };
    let unresolved_total = if direction == RelationshipDirection::References {
        match sqlx::query_scalar::<_, i64>(
            "SELECT count(*) FROM unresolved_references WHERE citing_work_id=$1",
        )
        .bind(&resolved_id)
        .fetch_one(&pool)
        .await
        {
            Ok(total) => Some(total),
            Err(_) => {
                error!("unresolved citation reference count failed");
                return api_error(
                    StatusCode::INTERNAL_SERVER_ERROR,
                    "Citation evidence could not be loaded.",
                );
            }
        }
    } else {
        None
    };
    let unresolved_references = if direction == RelationshipDirection::References {
        sqlx::query_as::<_, UnresolvedCitationReference>("SELECT provider, external_identifier, source_release, reason, discovered_at FROM unresolved_references WHERE citing_work_id=$1 ORDER BY provider, source_release, external_identifier LIMIT $2 OFFSET $3")
            .bind(&resolved_id).bind(limit).bind(offset).fetch_all(&pool).await
    } else {
        Ok(Vec::new())
    };
    let unresolved_references = match unresolved_references {
        Ok(rows) => rows,
        Err(_) => {
            error!("unresolved citation references lookup failed");
            return api_error(
                StatusCode::INTERNAL_SERVER_ERROR,
                "Citation evidence could not be loaded.",
            );
        }
    };
    let source_coverage = sqlx::query_as::<_, CitationSourceCoverage>(r#"
        SELECT d.id AS release_id, d.source, d.source_release, d.retrieved_at,
          COALESCE(cs.citation_edges,0)::bigint AS citation_edges,
          COALESCE(ur.unresolved_references,0)::bigint AS unresolved_references,
          jsonb_build_object(
            'referencesSeen', d.manifest #> '{publish_report,references_seen}',
            'duplicateReferencesInSource', d.manifest #> '{publish_report,duplicate_references_in_source}',
            'canonicalEdgesAlreadyPresent', d.manifest #> '{publish_report,citation_edges_already_present}',
            'selfReferencesSkipped', d.manifest #> '{publish_report,self_references_skipped}',
            'chronologyAnomaliesPreserved', d.manifest #> '{publish_report,chronology_anomalies_preserved}',
            'recordsQuarantined', d.manifest #> '{records_quarantined}') AS report
        FROM dataset_releases d
        LEFT JOIN (SELECT provider, source_release, count(*) AS citation_edges FROM citation_sources GROUP BY provider, source_release) cs
          ON cs.provider=d.source AND cs.source_release=d.id
        LEFT JOIN (SELECT provider, source_release, count(*) AS unresolved_references FROM unresolved_references GROUP BY provider, source_release) ur
          ON ur.provider=d.source AND ur.source_release=d.id
        WHERE d.published_at IS NOT NULL
        ORDER BY d.published_at DESC, d.source, d.id
    "#).fetch_all(&pool).await;
    let source_coverage = match source_coverage {
        Ok(rows) => rows,
        Err(_) => {
            error!("citation source coverage lookup failed");
            return api_error(
                StatusCode::INTERNAL_SERVER_ERROR,
                "Citation source coverage could not be loaded.",
            );
        }
    };
    Json(CitationEvidenceResponse {
        source: "EvidenceGraph indexed corpus",
        retrieved_at: chrono::Utc::now().to_rfc3339(),
        // The response combines source releases; individual release scopes are
        // reported in source_coverage and on each evidence record.
        dataset_release_id: None,
        work_id: resolved_id,
        direction: direction_name,
        total,
        edges,
        unresolved_total,
        unresolved_references,
        source_coverage,
    })
    .into_response()
}

async fn observatory(
    State(state): State<AppState>,
    params: Result<Query<ObservatoryParams>, QueryRejection>,
) -> Response {
    let Query(params) = match params {
        Ok(params) => params,
        Err(_) => {
            return api_error(
                StatusCode::BAD_REQUEST,
                "Observatory query parameters are malformed.",
            );
        }
    };
    if params
        .release_id
        .as_ref()
        .is_some_and(|id| id.is_empty() || id.len() > 256 || id.chars().any(char::is_control))
    {
        return api_error(
            StatusCode::BAD_REQUEST,
            "Release identifier must contain 1–256 bytes and no control characters.",
        );
    }
    let Some(pool) = state.pool else {
        return api_error(
            StatusCode::SERVICE_UNAVAILABLE,
            "The research database is not connected. Release metrics are unavailable.",
        );
    };
    let releases = match sqlx::query_as::<_, ObservatoryRelease>(
        "SELECT id, source, source_release, retrieved_at, published_at, manifest FROM dataset_releases WHERE published_at IS NOT NULL ORDER BY published_at DESC",
    ).fetch_all(&pool).await {
        Ok(rows) => rows,
        Err(_) => {
            error!("observatory release lookup failed");
            return api_error(StatusCode::INTERNAL_SERVER_ERROR, "Release metrics could not be loaded.");
        }
    };
    let release = match params.release_id {
        Some(id) => match releases.iter().find(|item| item.id == id) {
            Some(item) => item.clone(),
            None => return api_error(StatusCode::NOT_FOUND, "The requested published release was not found."),
        },
        None => match releases.first() {
            Some(item) => item.clone(),
            None => return Json(serde_json::json!({"generatedAt": chrono::Utc::now().to_rfc3339(), "available": false, "reason": "No published dataset releases are available.", "releases": []})).into_response(),
        },
    };
    let coverage = match sqlx::query_as::<_, ObservatoryCoverageRow>(r#"
        WITH scoped AS (SELECT DISTINCT work_id FROM work_identifiers WHERE provider=$1 AND source_release=$2)
        SELECT count(w.id)::bigint AS work_count,
          count(*) FILTER (WHERE w.doi IS NOT NULL)::bigint AS doi,
          count(*) FILTER (WHERE w.abstract_text IS NOT NULL)::bigint AS abstract_text,
          count(*) FILTER (WHERE w.publication_year IS NOT NULL)::bigint AS publication_year,
          count(*) FILTER (WHERE w.work_type IS NOT NULL)::bigint AS work_type,
          count(*) FILTER (WHERE w.venue IS NOT NULL)::bigint AS venue,
          count(*) FILTER (WHERE jsonb_array_length(w.authors)>0)::bigint AS authors,
          count(*) FILTER (WHERE jsonb_array_length(w.topics)>0)::bigint AS topics,
          count(*) FILTER (WHERE w.open_access IS NOT NULL)::bigint AS open_access,
          count(*) FILTER (WHERE w.is_retracted IS NOT NULL)::bigint AS retracted
        FROM scoped s JOIN works w ON w.id=s.work_id
    "#).bind(&release.source).bind(&release.id).fetch_one(&pool).await {
        Ok(row) => row,
        Err(_) => {
            error!("observatory field coverage lookup failed");
            return api_error(StatusCode::INTERNAL_SERVER_ERROR, "Release field coverage could not be loaded.");
        }
    };
    let field_counts = [
        ("DOI", coverage.doi),
        ("Abstract", coverage.abstract_text),
        ("Publication year", coverage.publication_year),
        ("Publication type", coverage.work_type),
        ("Venue", coverage.venue),
        ("Authors", coverage.authors),
        ("Topics", coverage.topics),
        ("Open access status", coverage.open_access),
        ("Retraction status", coverage.retracted),
    ];
    let fields: Vec<_> = field_counts.iter().map(|(field, observed)| serde_json::json!({
        "field": field, "observed": observed, "missing": coverage.work_count-observed, "scope": coverage.work_count
    })).collect();
    let by_year = sqlx::query_as::<_, ObservatoryDimensionRow>(r#"
        WITH scoped AS (SELECT DISTINCT work_id FROM work_identifiers WHERE provider=$1 AND source_release=$2)
        SELECT COALESCE(w.publication_year::text,'Unknown') AS value, count(*)::bigint AS work_count,
          count(*) FILTER (WHERE w.doi IS NOT NULL)::bigint AS doi,
          count(*) FILTER (WHERE w.abstract_text IS NOT NULL)::bigint AS abstract_text,
          count(*) FILTER (WHERE w.publication_year IS NOT NULL)::bigint AS publication_year,
          count(*) FILTER (WHERE w.venue IS NOT NULL)::bigint AS venue,
          count(*) FILTER (WHERE jsonb_array_length(w.authors)>0)::bigint AS authors,
          count(*) FILTER (WHERE jsonb_array_length(w.topics)>0)::bigint AS topics
        FROM scoped s JOIN works w ON w.id=s.work_id GROUP BY w.publication_year ORDER BY w.publication_year DESC NULLS LAST
    "#).bind(&release.source).bind(&release.id).fetch_all(&pool).await;
    let by_type = sqlx::query_as::<_, ObservatoryDimensionRow>(r#"
        WITH scoped AS (SELECT DISTINCT work_id FROM work_identifiers WHERE provider=$1 AND source_release=$2)
        SELECT COALESCE(w.work_type,'Unknown') AS value, count(*)::bigint AS work_count,
          count(*) FILTER (WHERE w.doi IS NOT NULL)::bigint AS doi,
          count(*) FILTER (WHERE w.abstract_text IS NOT NULL)::bigint AS abstract_text,
          count(*) FILTER (WHERE w.publication_year IS NOT NULL)::bigint AS publication_year,
          count(*) FILTER (WHERE w.venue IS NOT NULL)::bigint AS venue,
          count(*) FILTER (WHERE jsonb_array_length(w.authors)>0)::bigint AS authors,
          count(*) FILTER (WHERE jsonb_array_length(w.topics)>0)::bigint AS topics
        FROM scoped s JOIN works w ON w.id=s.work_id GROUP BY w.work_type ORDER BY work_count DESC, value
    "#).bind(&release.source).bind(&release.id).fetch_all(&pool).await;
    let (by_year, by_type) = match (by_year, by_type) {
        (Ok(years), Ok(types)) => (years, types),
        _ => {
            error!("observatory coverage dimension lookup failed");
            return api_error(
                StatusCode::INTERNAL_SERVER_ERROR,
                "Release coverage dimensions could not be loaded.",
            );
        }
    };
    let providers = sqlx::query_as::<_, ObservatoryCountRow>(
        r#"
        SELECT provider AS label, count(*)::bigint AS count FROM work_identifiers
        WHERE provider=$1 AND source_release=$2 GROUP BY provider ORDER BY provider
    "#,
    )
    .bind(&release.source)
    .bind(&release.id)
    .fetch_all(&pool)
    .await;
    let statuses = sqlx::query_as::<_, ObservatoryCountRow>(r#"
        SELECT resolution_status AS label, count(*)::bigint AS count FROM work_identifiers
        WHERE provider=$1 AND source_release=$2 GROUP BY resolution_status ORDER BY resolution_status
    "#).bind(&release.source).bind(&release.id).fetch_all(&pool).await;
    let (providers, statuses) = match (providers, statuses) {
        (Ok(providers), Ok(statuses)) => (providers, statuses),
        _ => {
            error!("observatory provenance lookup failed");
            return api_error(
                StatusCode::INTERNAL_SERVER_ERROR,
                "Release provenance metrics could not be loaded.",
            );
        }
    };
    let edges = sqlx::query_scalar::<_, i64>(
        "SELECT count(*) FROM citation_sources WHERE provider=$1 AND source_release=$2",
    )
    .bind(&release.source)
    .bind(&release.id)
    .fetch_one(&pool)
    .await;
    let unresolved = sqlx::query_scalar::<_, i64>(
        "SELECT count(*) FROM unresolved_references WHERE provider=$1 AND source_release=$2",
    )
    .bind(&release.source)
    .bind(&release.id)
    .fetch_one(&pool)
    .await;
    let contexts = sqlx::query_scalar::<_, i64>(
        "SELECT count(*) FROM citation_contexts WHERE provider=$1 AND source_release=$2",
    )
    .bind(&release.source)
    .bind(&release.id)
    .fetch_one(&pool)
    .await;
    let (edges, unresolved, contexts) = match (edges, unresolved, contexts) {
        (Ok(edges), Ok(unresolved), Ok(contexts)) => (edges, unresolved, contexts),
        _ => {
            error!("observatory relationship metric lookup failed");
            return api_error(
                StatusCode::INTERNAL_SERVER_ERROR,
                "Release relationship metrics could not be loaded.",
            );
        }
    };
    let dimension_json = |rows: &[ObservatoryDimensionRow]| {
        rows.iter().map(|row| serde_json::json!({
        "value": row.value, "works": row.work_count,
        "fields": {"doi": row.doi, "abstract": row.abstract_text, "publicationYear": row.publication_year,
          "venue": row.venue, "authors": row.authors, "topics": row.topics}
    })).collect::<Vec<_>>()
    };
    let manifest = release.manifest.0;
    Json(serde_json::json!({
        "generatedAt": chrono::Utc::now().to_rfc3339(), "available": true,
        "release": {"id": release.id, "source": release.source, "sourceRelease": release.source_release,
          "retrievedAt": release.retrieved_at, "publishedAt": release.published_at},
        "releases": releases.iter().map(|item| serde_json::json!({"id": item.id, "source": item.source,
          "sourceRelease": item.source_release, "retrievedAt": item.retrieved_at, "publishedAt": item.published_at})).collect::<Vec<_>>(),
        "counts": {"works": coverage.work_count, "citationEdges": edges, "unresolvedReferences": unresolved,
          "citationContextObservations": contexts},
        "fieldCoverage": fields, "byYear": dimension_json(&by_year), "byPublicationType": dimension_json(&by_type),
        "providerCoverage": providers.iter().map(|row| serde_json::json!({"provider": row.label,
          "identifiers": row.count})).collect::<Vec<_>>(),
        "metadataProviderCoverage": {"status": "unavailable", "reason": "Field-level provider provenance is not stored in the current schema."},
        "identityResolution": statuses.iter().map(|row| serde_json::json!({"status": row.label, "identifiers": row.count})).collect::<Vec<_>>(),
        "validation": {"recordsReceived": manifest.get("records_received"), "recordsNormalized": manifest.get("records_normalized"),
          "recordsQuarantined": manifest.get("records_quarantined"), "publishReport": manifest.get("publish_report")},
        "licensing": {"dataLicense": manifest.get("data_license"), "sourceRelease": release.source_release},
        "embeddings": {"status": "unavailable", "reason": "The current database schema has no versioned embedding store."}
    })).into_response()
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
                Err(_) => {
                    warn!("database unavailable; API will start in degraded mode");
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
    let allowed_origin = parse_allowed_origin(&allowed_origin)?;
    let cors = CorsLayer::new()
        .allow_origin(allowed_origin)
        .allow_methods([Method::GET])
        .allow_headers([axum::http::header::ACCEPT, axum::http::header::CONTENT_TYPE])
        .expose_headers([axum::http::HeaderName::from_static("x-request-id")]);
    let app_state = AppState {
        pool,
        rate_limits: Arc::new(Mutex::new(HashMap::new())),
    };
    let app = Router::new()
        .route("/openapi.json", get(openapi))
        .route("/health", get(health))
        .route("/ready", get(ready))
        .route("/api/v1/search", get(search))
        .route("/api/v1/works/{work_id}/relationships", get(relationships))
        .route(
            "/api/v1/works/{work_id}/citation-contexts",
            get(citation_contexts),
        )
        .route(
            "/api/v1/works/{work_id}/citation-evidence",
            get(citation_evidence),
        )
        .route("/api/v1/observatory", get(observatory))
        .fallback(not_found)
        .method_not_allowed_fallback(method_not_allowed)
        .layer(middleware::from_fn(rate_limit))
        .layer(RequestBodyLimitLayer::new(1024))
        .layer(axum::Extension(app_state.clone()))
        .with_state(app_state.clone())
        .layer(TimeoutLayer::with_status_code(
            StatusCode::REQUEST_TIMEOUT,
            Duration::from_secs(12),
        ))
        .layer(CompressionLayer::new())
        .layer(cors)
        .layer(TraceLayer::new_for_http())
        .layer(middleware::from_fn(normalize_errors))
        .layer(middleware::from_fn(request_id));

    let address: SocketAddr = format!(
        "0.0.0.0:{}",
        env::var("PORT").unwrap_or_else(|_| "8080".to_owned())
    )
    .parse()?;
    let listener = tokio::net::TcpListener::bind(address).await?;
    info!(%address, "EvidenceGraph API listening");
    axum::serve(
        listener,
        app.into_make_service_with_connect_info::<SocketAddr>(),
    )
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
        RATE_LIMIT_REQUESTS, RateBucket, RateDecision, RelationshipDirection, RelationshipParams,
        SearchParams, consume_rate_limit, parse_allowed_origin, validate_relationship_params,
        validate_search, validate_work_id,
    };
    use std::{collections::HashMap, net::IpAddr, str::FromStr, time::Instant};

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
                cursor: None,
            }),
            Ok((RelationshipDirection::References, 24, 0, None)),
        );
        assert!(
            validate_relationship_params(RelationshipParams {
                direction: "similarity".to_owned(),
                limit: Some(24),
                offset: None,
                cursor: None,
            })
            .is_err()
        );
        assert!(
            validate_relationship_params(RelationshipParams {
                direction: "citations".to_owned(),
                limit: Some(51),
                offset: None,
                cursor: None,
            })
            .is_err()
        );
        assert_eq!(
            validate_relationship_params(RelationshipParams {
                direction: "citations".to_owned(),
                limit: Some(50),
                offset: Some(10_000),
                cursor: None,
            }),
            Ok((RelationshipDirection::Citations, 50, 10_000, None)),
        );
        assert!(
            validate_relationship_params(RelationshipParams {
                direction: "citations".to_owned(),
                limit: Some(0),
                offset: Some(0),
                cursor: None,
            })
            .is_err()
        );
        assert!(
            validate_relationship_params(RelationshipParams {
                direction: "references".to_owned(),
                limit: Some(24),
                offset: Some(-1),
                cursor: None,
            })
            .is_err()
        );
        assert!(
            validate_relationship_params(RelationshipParams {
                direction: "references".to_owned(),
                limit: Some(24),
                offset: Some(10_001),
                cursor: None,
            })
            .is_err()
        );
    }

    #[test]
    fn cursor_pagination_is_validated_and_legacy_offset_remains_available() {
        assert_eq!(
            validate_relationship_params(RelationshipParams {
                direction: "references".to_owned(),
                limit: Some(10),
                offset: None,
                cursor: Some("work-abc".to_owned()),
            }),
            Ok((
                RelationshipDirection::References,
                10,
                0,
                Some("work-abc".to_owned())
            )),
        );
        assert!(
            validate_relationship_params(RelationshipParams {
                direction: "references".to_owned(),
                limit: Some(10),
                offset: Some(5),
                cursor: Some("work-abc".to_owned()),
            })
            .is_err()
        );
        assert!(
            validate_relationship_params(RelationshipParams {
                direction: "references".to_owned(),
                limit: Some(10),
                offset: Some(0),
                cursor: Some("work-abc".to_owned()),
            })
            .is_err()
        );
    }

    #[test]
    fn work_identifier_has_a_strict_size_and_control_character_bound() {
        assert_eq!(validate_work_id("  W123  ".into()), Ok("W123".into()));
        assert!(validate_work_id("x".repeat(257)).is_err());
        assert!(validate_work_id("bad\nid".into()).is_err());
    }

    #[test]
    fn cors_origin_requires_one_exact_http_origin() {
        assert!(parse_allowed_origin("https://research.example").is_ok());
        assert!(parse_allowed_origin("*").is_err());
        assert!(parse_allowed_origin("https://research.example/path").is_err());
        assert!(parse_allowed_origin("file:///tmp").is_err());
    }

    #[test]
    fn per_ip_rate_limit_stops_at_configured_window_budget() {
        let now = Instant::now();
        let ip = IpAddr::from_str("192.0.2.10").unwrap();
        let mut buckets = HashMap::<IpAddr, RateBucket>::new();
        for _ in 0..RATE_LIMIT_REQUESTS {
            assert_eq!(
                consume_rate_limit(&mut buckets, ip, now),
                RateDecision::Allowed
            );
        }
        assert_eq!(
            consume_rate_limit(&mut buckets, ip, now),
            RateDecision::Limited
        );
        assert_eq!(
            consume_rate_limit(&mut buckets, ip, now + std::time::Duration::from_secs(60)),
            RateDecision::Allowed,
        );
    }

    #[test]
    fn published_openapi_contract_covers_implemented_routes_and_response_fields() {
        let contract: serde_json::Value =
            serde_json::from_str(include_str!("../../../docs/openapi.json")).unwrap();
        assert_eq!(contract["openapi"], "3.1.0");
        let paths = contract["paths"].as_object().unwrap();
        for path in [
            "/openapi.json",
            "/health",
            "/ready",
            "/api/v1/search",
            "/api/v1/works/{work_id}/relationships",
            "/api/v1/works/{work_id}/citation-contexts",
            "/api/v1/works/{work_id}/citation-evidence",
            "/api/v1/observatory",
        ] {
            assert!(
                paths.get(path).and_then(|item| item.get("get")).is_some(),
                "contract omits GET {path}"
            );
        }
        assert!(
            contract["components"]["schemas"]["RelationshipResponse"]["properties"]
                .get("nextCursor")
                .is_some()
        );
        assert!(contract["components"]["headers"].get("RequestId").is_some());
        assert!(
            contract["components"]["schemas"]["CitationContext"]["properties"]
                .get("license_note")
                .is_some()
        );
        assert!(contract["paths"]["/api/v1/search"]["get"]["responses"]["200"]["headers"]["X-Request-Id"].is_object());
        assert!(
            contract["components"]["schemas"]["CitationEvidenceResponse"]["properties"]
                .get("sourceCoverage")
                .is_some()
        );
    }
}
