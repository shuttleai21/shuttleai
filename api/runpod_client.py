"""Minimal RunPod Serverless client (queue endpoint): submit + status."""
from __future__ import annotations

import json
import urllib.request


class RunPod:
    def __init__(self, api_key: str, endpoint_id: str):
        self.key, self.base = api_key, f"https://api.runpod.ai/v2/{endpoint_id}"

    def _call(self, method: str, path: str, body: dict | None = None) -> dict:
        req = urllib.request.Request(
            self.base + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())

    def submit(self, payload: dict, webhook: str | None = None) -> str:
        body = {"input": payload}
        if webhook:
            body["webhook"] = webhook
        return self._call("POST", "/run", body)["id"]

    def health(self) -> dict:
        """Endpoint health: {"jobs": {inQueue, inProgress, ...}, "workers": {idle, initializing, running, throttled, unhealthy, ready}}."""
        return self._call("GET", "/health")

    def status(self, run_id: str) -> dict:
        """{"status": IN_QUEUE|IN_PROGRESS|COMPLETED|FAILED|CANCELLED|TIMED_OUT, "output": ...}"""
        return self._call("GET", f"/status/{run_id}")
