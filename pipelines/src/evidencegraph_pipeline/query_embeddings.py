from __future__ import annotations

import json
import math
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

from evidencegraph_pipeline.embeddings import (
    SPECTER2_MODEL,
    SPECTER2_MODEL_REVISION,
)

SPECTER2_QUERY_ADAPTER = "allenai/specter2_adhoc_query"
SPECTER2_QUERY_ADAPTER_REVISION = "3f4448817028388648a74349ece07af4518ec5bd"


class Specter2QueryEncoder:
    def __init__(self, device: str = "auto") -> None:
        try:
            import torch
            from adapters import AutoAdapterModel
            from transformers import AutoTokenizer
        except ImportError as error:
            raise RuntimeError(
                "Query embedding support requires the pipeline 'embeddings' extra."
            ) from error
        self.torch = torch
        self.tokenizer = AutoTokenizer.from_pretrained(
            SPECTER2_MODEL, revision=SPECTER2_MODEL_REVISION
        )
        self.model = AutoAdapterModel.from_pretrained(
            SPECTER2_MODEL, revision=SPECTER2_MODEL_REVISION
        )
        self.model.load_adapter(
            SPECTER2_QUERY_ADAPTER,
            version=SPECTER2_QUERY_ADAPTER_REVISION,
            source="hf",
            load_as="specter2_adhoc_query",
            set_active=True,
        )
        if device == "auto":
            if torch.cuda.is_available():
                device = "cuda"
            elif getattr(torch.backends, "mps", None) and torch.backends.mps.is_available():
                device = "mps"
            else:
                device = "cpu"
        if device == "cuda" and not torch.cuda.is_available():
            raise ValueError("CUDA was requested but is unavailable.")
        if device == "mps" and not (
            getattr(torch.backends, "mps", None) and torch.backends.mps.is_available()
        ):
            raise ValueError("MPS was requested but is unavailable.")
        if device not in {"cpu", "cuda", "mps"}:
            raise ValueError("Device must be auto, cpu, cuda, or mps.")
        self.device = torch.device(device)
        self.model.to(self.device)
        self.model.eval()
        self.dimension = int(self.model.config.hidden_size)

    def encode(self, query: str) -> list[float]:
        inputs = self.tokenizer(
            [query],
            padding=True,
            truncation=True,
            max_length=512,
            return_tensors="pt",
            return_token_type_ids=False,
        )
        inputs = {name: tensor.to(self.device) for name, tensor in inputs.items()}
        with self.torch.inference_mode():
            output = self.model(**inputs)
        vector = output.last_hidden_state[:, 0, :].detach().float().cpu().tolist()[0]
        values = [float(value) for value in vector]
        if len(values) != self.dimension or not all(math.isfinite(value) for value in values):
            raise RuntimeError("The query encoder returned invalid vector values.")
        if not any(values):
            raise RuntimeError("The query encoder returned a zero vector.")
        return values


def serve_query_embeddings(host: str, port: int, device: str) -> None:
    encoder = Specter2QueryEncoder(device=device)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/health":
                self._respond(200, {"status": "ok", "dimension": encoder.dimension})
            else:
                self._respond(404, {"error": "Not found."})

        def do_POST(self) -> None:
            if self.path != "/embed":
                self._respond(404, {"error": "Not found."})
                return
            length = self.headers.get("Content-Length", "")
            if not length.isdecimal() or int(length) > 4096:
                self._respond(413, {"error": "Request body exceeds the 4096-byte limit."})
                return
            try:
                payload = json.loads(self.rfile.read(int(length)))
                query = payload.get("query") if isinstance(payload, dict) else None
                if not isinstance(query, str) or not 2 <= len(query.strip()) <= 240:
                    self._respond(400, {"error": "Query text must contain 2–240 characters."})
                    return
                vector = encoder.encode(query.strip())
            except (json.JSONDecodeError, UnicodeDecodeError):
                self._respond(400, {"error": "Request body must be a JSON object."})
                return
            except (RuntimeError, ValueError, TypeError, OSError, IndexError):
                self._respond(503, {"error": "Query embedding is unavailable."})
                return
            self._respond(200, {
                "embedding": vector,
                "dimension": encoder.dimension,
                "modelId": SPECTER2_MODEL,
                "modelRevision": SPECTER2_MODEL_REVISION,
                "adapterId": SPECTER2_QUERY_ADAPTER,
                "adapterRevision": SPECTER2_QUERY_ADAPTER_REVISION,
            })

        def _respond(self, status: int, value: dict[str, Any]) -> None:
            body = json.dumps(value, allow_nan=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = HTTPServer((host, port), Handler)
    try:
        server.serve_forever()
    finally:
        server.server_close()
