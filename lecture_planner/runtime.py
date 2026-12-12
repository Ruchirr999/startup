"""Versioned, validated stage checkpoints; independent usage and failure records."""
import json
import fcntl
import os
import threading
import time
from pathlib import Path
from uuid import uuid4
from .validation import content_hash

PIPELINE_VERSION = "chatgpt-phase1-1"
SCHEMA_VERSION = "2.0"


def save(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        temp.write_text(json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


class RunStore:
    """One process owns a run directory. Lock protects concurrent stage journals."""
    def __init__(self, run, config):
        self.run = Path(run)
        self.run.mkdir(parents=True, exist_ok=True)
        self.owner = (self.run / ".run.lock").open("a")
        try:
            fcntl.flock(self.owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            self.owner.close()
            raise ValueError("Another process is using this run directory") from None
        self.path = self.run / "manifest.json"
        self.lock = threading.RLock()
        if self.path.exists():
            self.manifest = json.loads(self.path.read_text())
            if self.manifest["config"] != config:
                self.close()
                raise ValueError("Resume configuration differs; use original settings or create a new run")
        else:
            self.manifest = {"run_id": self.run.name, "config": config, "status": "created",
                             "execution_completed": False, "stages": {}}
        self.started = time.monotonic()
        self.prior_wall_seconds = self.manifest.get("metrics", {}).get("wall_seconds", 0)
        self.set_status("running", execution_completed=False)

    def close(self):
        if not self.owner.closed:
            fcntl.flock(self.owner, fcntl.LOCK_UN)
            self.owner.close()

    def set_status(self, status, **fields):
        with self.lock:
            self.manifest.update(status=status, **fields)
            save(self.path, self.manifest)

    def _record(self, name, **fields):
        with self.lock:
            stage = self.manifest["stages"].setdefault(name, {})
            stage.update(fields)
            save(self.path, self.manifest)

    def stage(self, name, schema, inputs, work, check=None, factory=None, cache_if=None):
        """Cache only validated results, tied to versioned stage inputs.
        Each stage owns a client (including repair calls); no shared usage cursor.
        Corrupt/invalid checkpoints are quarantined and regenerated.
        """
        fingerprint = content_hash({"version": PIPELINE_VERSION, "stage": name,
                                    "schema": schema.model_json_schema(), "inputs": inputs})
        path = self.run / "checkpoints" / f"{name}.json"
        if path.exists():
            try:
                cached = json.loads(path.read_text())
                if cached["fingerprint"] != fingerprint:
                    raise ValueError("stale checkpoint")
                if cached.get("result_hash") != content_hash(cached["result"]):
                    raise ValueError("checkpoint content checksum mismatch")
                result = schema.model_validate(cached["result"])
                if check:
                    check(result)
                self._record(name, status="completed", cache_hit=True, fingerprint=fingerprint)
                return result
            except (OSError, KeyError, TypeError, ValueError):
                path.rename(path.with_name(f"{name}.invalid-{uuid4().hex}.json"))
        with self.lock:
            attempt = self.manifest["stages"].get(name, {}).get("attempts", 0) + 1
        self._record(name, status="running", fingerprint=fingerprint, attempts=attempt,
                     cache_hit=False, error=None)
        started = time.monotonic()
        client = None
        usage = []
        request_count = 0
        try:
            client = factory() if factory else None
            raw = self.run / "raw" / f"{name}.attempt-{attempt}.json"
            raw.parent.mkdir(exist_ok=True)
            result = schema.model_validate(work(client, raw))
            if check:
                check(result)
            complete = cache_if is None or cache_if(result)
            if complete:
                payload = result.model_dump(mode="json")
                save(path, {"fingerprint": fingerprint, "result_hash": content_hash(payload), "result": payload})
            self._record(name, status="completed" if complete else "pending")
            return result
        except Exception as exc:
            self._record(name, status="failed", error={"type": type(exc).__name__,
                                                       "code": getattr(exc, "code", None)})
            raise
        finally:
            if client:
                usage = list(getattr(client, "usage", []))
                request_count = getattr(client, "request_count", len(usage))
                try:
                    client.close()
                except Exception:
                    pass  # cleanup must not mask processing success/failure
            with self.lock:
                prior = self.manifest["stages"][name].get("usage", [])
                elapsed = self.manifest["stages"][name].get("seconds", 0)
                self._record(name, usage=prior + usage, request_count=self.manifest["stages"][name].get("request_count", 0)+request_count, seconds=round(elapsed + time.monotonic()-started, 3))

    def metrics(self):
        with self.lock:
            stages = self.manifest["stages"]
            calls = [usage for stage in stages.values() for usage in stage.get("usage", [])]
            return {"stages_completed": sum(s["status"] == "completed" for s in stages.values()),
                    "stages_failed": sum(s["status"] == "failed" for s in stages.values()),
                    "provider_responses": len(calls),
                    "provider_requests": sum(s.get("request_count", 0) for s in stages.values()),
                    "prompt_tokens": sum(u.get("prompt_token_count") or 0 for u in calls),
                    "output_tokens": sum(u.get("candidates_token_count") or 0 for u in calls),
                    "total_tokens": sum(u.get("total_token_count") or 0 for u in calls),
                    "stage_seconds_sum": round(sum(s.get("seconds", 0) for s in stages.values()), 3),
                    "wall_seconds": round(self.prior_wall_seconds + time.monotonic()-self.started, 3)}
