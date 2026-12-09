export type SearchFilters = {
  retrievalMode: "keyword" | "semantic" | "hybrid";
  identifier: string;
  authorId: string;
  venueId: string;
  institutionId: string;
  topicId: string;
  language: string;
  publicationType: string;
  fromDate: string;
  toDate: string;
  minCitations: string;
  maxCitations: string;
  openAccess: "any" | "true" | "false";
  abstract: "any" | "true" | "false";
  fullText: "any" | "true" | "false";
  retracted: "any" | "true" | "false";
  sort: "relevance" | "date" | "citations" | "title";
  sortDirection: "asc" | "desc";
  page: number;
  view: "list" | "table";
};

export const defaultSearchFilters: SearchFilters = {
  retrievalMode: "keyword",
  identifier: "",
  authorId: "",
  venueId: "",
  institutionId: "",
  topicId: "",
  language: "",
  publicationType: "",
  fromDate: "",
  toDate: "",
  minCitations: "",
  maxCitations: "",
  openAccess: "any",
  abstract: "any",
  fullText: "any",
  retracted: "any",
  sort: "relevance",
  sortDirection: "desc",
  page: 1,
  view: "list",
};

const doiPattern = /^10\.\d{4,9}\/[^\s?#,|]+$/i;
const entityPatterns = {
  authorId: /^(?:https:\/\/openalex\.org\/)?A\d+$/i,
  venueId: /^(?:https:\/\/openalex\.org\/)?S\d+$/i,
  institutionId: /^(?:https:\/\/openalex\.org\/)?I\d+$/i,
  topicId: /^(?:https:\/\/openalex\.org\/)?T\d+$/i,
};

export function readSearchFilters(params: URLSearchParams): SearchFilters {
  const page = Number(params.get("page") ?? "1");
  const sort = params.get("sort");
  const retrievalMode = params.get("mode");
  const view = params.get("view");
  const choice = (key: string): "any" | "true" | "false" => {
    const value = params.get(key);
    return value === "true" || value === "false" ? value : "any";
  };
  return {
    retrievalMode: retrievalMode === "semantic" || retrievalMode === "hybrid" ? retrievalMode : "keyword",
    identifier: params.get("doi") ?? "",
    authorId: params.get("author") ?? "",
    venueId: params.get("venue") ?? "",
    institutionId: params.get("institution") ?? "",
    topicId: params.get("topic") ?? "",
    language: params.get("language") ?? "",
    publicationType: params.get("type") ?? "",
    fromDate: params.get("from") ?? "",
    toDate: params.get("to") ?? "",
    minCitations: params.get("cited_min") ?? "",
    maxCitations: params.get("cited_max") ?? "",
    openAccess: choice("open_access"),
    abstract: choice("abstract"),
    fullText: choice("full_text"),
    retracted: choice("retracted"),
    sort: sort === "date" || sort === "citations" || sort === "title" ? sort : "relevance",
    sortDirection: params.get("direction") === "asc" ? "asc" : "desc",
    page: Number.isInteger(page) && page >= 1 ? page : 1,
    view: view === "table" ? "table" : "list",
  };
}

export function validateSearchFilters(filters: SearchFilters) {
  const doi = filters.identifier.replace(/^https?:\/\/(dx\.)?doi\.org\//i, "");
  if (filters.identifier && (filters.identifier.length > 256 || !doiPattern.test(doi))) return "Enter a valid DOI.";
  for (const [key, pattern] of Object.entries(entityPatterns)) {
    const value = filters[key as keyof typeof entityPatterns];
    if (value && (value.length > 256 || !pattern.test(value))) {
      const label = key.replace(/Id$/, " ID").replace(/^./, (letter) => letter.toUpperCase());
      return `Enter a stable OpenAlex ${label}.`;
    }
  }
  if (filters.language && !/^[a-z]{2,3}$/i.test(filters.language)) return "Language must be a 2–3 letter code.";
  if (filters.publicationType && !/^[a-z][a-z0-9_-]{1,39}$/i.test(filters.publicationType)) return "Enter a valid publication type.";
  const datePattern = /^\d{4}-\d{2}-\d{2}$/;
  const isDate = (value: string) => datePattern.test(value) && !Number.isNaN(Date.parse(`${value}T00:00:00Z`));
  const validCalendarDate = (value: string) => isDate(value) && new Date(`${value}T00:00:00Z`).toISOString().slice(0, 10) === value;
  if (filters.fromDate && !validCalendarDate(filters.fromDate)) return "Enter a valid start date (YYYY-MM-DD).";
  if (filters.toDate && !validCalendarDate(filters.toDate)) return "Enter a valid end date (YYYY-MM-DD).";
  if (filters.fromDate && filters.toDate && filters.fromDate > filters.toDate) return "Start date must be on or before end date.";
  for (const value of [filters.minCitations, filters.maxCitations]) {
    if (value && (!/^\d{1,10}$/.test(value) || Number(value) > 2_000_000_000)) return "Citation count filters must be whole numbers from 0 to 2,000,000,000.";
  }
  if (filters.minCitations && filters.maxCitations && Number(filters.minCitations) > Number(filters.maxCitations)) return "Minimum citations cannot exceed maximum citations.";
  if (!Number.isInteger(filters.page) || filters.page < 1 || filters.page > 200) return "Page must be between 1 and 200.";
  return null;
}

export function appendSearchFilters(params: URLSearchParams, filters: SearchFilters) {
  const values: Array<[string, string]> = [
    ["doi", filters.identifier], ["author", filters.authorId], ["venue", filters.venueId],
    ["mode", filters.retrievalMode],
    ["institution", filters.institutionId], ["topic", filters.topicId], ["language", filters.language],
    ["type", filters.publicationType], ["from", filters.fromDate], ["to", filters.toDate],
    ["cited_min", filters.minCitations], ["cited_max", filters.maxCitations],
    ["open_access", filters.openAccess], ["abstract", filters.abstract], ["full_text", filters.fullText],
    ["retracted", filters.retracted], ["sort", filters.sort], ["direction", filters.sortDirection],
    ["page", String(filters.page)], ["view", filters.view],
  ];
  for (const [key, value] of values) {
    if (value && !(value === "any" || (key === "mode" && value === "keyword") || (key === "sort" && value === "relevance") || (key === "direction" && value === "desc") || (key === "page" && value === "1") || (key === "view" && value === "list"))) params.set(key, value);
  }
  return params;
}

export function hasSearchFilters(filters: SearchFilters) {
  return Boolean(
    filters.identifier || filters.authorId || filters.venueId || filters.institutionId || filters.topicId ||
    filters.language || filters.publicationType || filters.fromDate || filters.toDate || filters.minCitations ||
    filters.maxCitations || filters.openAccess !== "any" || filters.abstract !== "any" || filters.fullText !== "any" || filters.retracted !== "any",
  );
}

export function describeSearchFilters(filters: SearchFilters) {
  return [
    filters.identifier ? `DOI ${filters.identifier}` : null,
    filters.authorId ? `Author ${filters.authorId}` : null,
    filters.venueId ? `Venue ${filters.venueId}` : null,
    filters.institutionId ? `Institution ${filters.institutionId}` : null,
    filters.topicId ? `Topic ${filters.topicId}` : null,
    filters.language ? `Language ${filters.language}` : null,
    filters.publicationType ? `Type ${filters.publicationType}` : null,
    filters.fromDate ? `From ${filters.fromDate}` : null,
    filters.toDate ? `Through ${filters.toDate}` : null,
    filters.minCitations ? `At least ${filters.minCitations} citations` : null,
    filters.maxCitations ? `At most ${filters.maxCitations} citations` : null,
    filters.openAccess !== "any" ? `Open access ${filters.openAccess}` : null,
    filters.abstract !== "any" ? `Abstract ${filters.abstract}` : null,
    filters.fullText !== "any" ? `Full text ${filters.fullText}` : null,
    filters.retracted !== "any" ? `Retracted ${filters.retracted}` : null,
  ].filter(Boolean).join("; ") || "No filters";
}
