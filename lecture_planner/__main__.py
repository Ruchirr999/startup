"""CLI for the unified lecture-to-notebook pipeline."""
import argparse
import json
import os
import sys
from pathlib import Path
from uuid import UUID, uuid4
from dotenv import load_dotenv
from .models import LectureEvidence, BlockPlan, Audit
from .runtime import RunStore, PIPELINE_VERSION, SCHEMA_VERSION
from .input_gate import fetch_youtube_duration
from .validation import normalize_youtube
from .output import finalize

def main():
    load_dotenv(Path(__file__).resolve().parents[1]/".env")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", nargs="?")
    parser.add_argument("--model")
    parser.add_argument("--language")
    parser.add_argument("--output", type=Path, default=Path("runs"))
    parser.add_argument("--resume", type=Path)
    parser.add_argument("--run-id", help="Explicit UUID for a new run (used by local server)")
    parser.add_argument("--duration", type=float, help="Manually verified video duration in seconds")
    parser.add_argument("--segment-seconds", type=int)
    parser.add_argument("--overlap", type=int)
    parser.add_argument("--workers", type=int, default=int(os.getenv("LECTURE_SEGMENT_WORKERS", "1")))
    parser.add_argument("--max-repairs", type=int)
    parser.add_argument("--notebook-id")
    parser.add_argument("--chapter-id")
    parser.add_argument("--prior-audit", type=Path)
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()
    try:
        if args.run_id and args.resume:
            raise ValueError("--run-id cannot be combined with --resume")
        new_run = args.output/str(UUID(args.run_id)) if args.run_id else None
        if new_run and new_run.exists():
            raise ValueError("Run ID already exists; use --resume")
        old = json.loads((args.resume/"manifest.json").read_text())["config"] if args.resume else {}
        if old and old.get("pipeline_version") != PIPELINE_VERSION:
            raise ValueError("Legacy run cannot resume under the new checkpoint contract; start a new run")
        def setting(name, default=None):
            value = getattr(args, name)
            if value is not None:
                return value
            return old.get(name, default)
        demo = args.demo or old.get("demo", False)
        source = args.url or old.get("url") or ("https://www.youtube.com/watch?v=DEMO0000000" if demo else "")
        vid, url = normalize_youtube(source)
        model = setting("model", os.getenv("GEMINI_MODEL", "gemini-3-flash-preview"))
        language = setting("language", "English")
        notebook_id, chapter_id = setting("notebook_id"), setting("chapter_id")
        if demo:
            run = args.resume or new_run or args.output/str(uuid4())
            config = {"schema_version": SCHEMA_VERSION, "pipeline_version": PIPELINE_VERSION, "url": url,
                      "video_id": vid, "model": model, "language": language, "demo": True,
                      "notebook_id": notebook_id, "chapter_id": chapter_id}
            store = RunStore(run, config)
            try:
                fixture = json.loads((Path(__file__).resolve().parents[1]/"examples/demo.json").read_text())
                finalize(run, config, LectureEvidence.model_validate(fixture["evidence"]),
                         BlockPlan.model_validate(fixture["plan"]), Audit.model_validate(fixture["audit"]), store, demo=True)
            finally:
                store.close()
            print(f"Offline demonstration saved to {run}")
            return 0
        from .segmented import run_segmented
        duration = args.duration if args.duration is not None else old.get("duration_seconds")
        if duration is None:
            duration = fetch_youtube_duration(url)
        if duration is None or duration <= 0:
            raise ValueError("Could not determine duration; supply --duration SECONDS (verified).")
        return run_segmented(url, duration, model=model, language=language, output=args.output,
                             resume=args.resume or new_run, segment_seconds=setting("segment_seconds", 360),
                             overlap=setting("overlap", 15), workers=args.workers,
                             max_repairs=setting("max_repairs", 3), notebook_id=notebook_id,
                             chapter_id=chapter_id, prior_audit=args.prior_audit)
    except (Exception, KeyboardInterrupt) as exc:
        print(f"Error: {exc if not isinstance(exc, KeyboardInterrupt) else 'Interrupted'}", file=sys.stderr)
        return 1

if __name__ == "__main__":
    raise SystemExit(main())
