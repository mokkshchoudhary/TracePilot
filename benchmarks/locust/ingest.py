"""Locust ingestion workload. Configure through TRACEPILOT_BENCH_* variables."""

import os
import random
import threading

from locust import HttpUser, constant, task

from benchmarks.common import make_payload

_lock = threading.Lock()
_counter = 0
_sent: set[int] = set()


class IngestUser(HttpUser):
    wait_time = constant(0)

    def on_start(self):
        self.key = os.environ["TRACEPILOT_API_KEY"]
        self.run_id = os.environ["TRACEPILOT_BENCH_RUN_ID"]
        self.seed = int(os.getenv("TRACEPILOT_BENCH_SEED", "1"))
        self.base_epoch_ms = int(os.getenv("TRACEPILOT_BENCH_BASE_MS", "0"))
        self.rng = random.Random(self.seed + id(self) % 100000)
        self.retry_rate = float(os.getenv("TRACEPILOT_BENCH_RETRY_RATE", "0.02"))
        self.past: list[dict] = []

    @task
    def send_trace(self):
        global _counter
        with _lock:
            if self.past and self.rng.random() < self.retry_rate:
                payload = self.rng.choice(self.past)
            else:
                _counter += 1
                seq = _counter
                payload = make_payload(self.run_id, seq, self.rng, base_epoch_ms=self.base_epoch_ms)
                self.past.append(payload)
            unique = payload["trace_id"] not in _sent
            if unique:
                _sent.add(payload["trace_id"])
        with self.client.post(
            "/v1/traces",
            json=payload,
            headers={"Authorization": f"Bearer {self.key}"},
            name="POST /v1/traces",
            catch_response=True,
        ) as response:
            if response.status_code not in (200, 201):
                response.failure(f"HTTP {response.status_code}")
