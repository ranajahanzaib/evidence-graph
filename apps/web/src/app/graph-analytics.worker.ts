import {
  deriveGraphAnalytics,
  type AnalyticsWork,
  type GraphAnalytics,
} from "./graph-analytics";

type Request = { requestId: number; works: AnalyticsWork[] };
type Response =
  | { requestId: number; metrics: GraphAnalytics }
  | { requestId: number; error: string };

const workerScope = globalThis as unknown as {
  addEventListener: (
    type: "message",
    listener: (event: MessageEvent<Request>) => void,
  ) => void;
  postMessage: (message: Response) => void;
};

workerScope.addEventListener("message", ({ data }) => {
  try {
    workerScope.postMessage({
      requestId: data.requestId,
      metrics: deriveGraphAnalytics(data.works),
    });
  } catch {
    workerScope.postMessage({
      requestId: data.requestId,
      error: "Graph metrics could not be calculated for this scope.",
    });
  }
});
