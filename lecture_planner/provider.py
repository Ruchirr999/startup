import os
import re
import json
import time
import httpx
from pathlib import Path
from .repair import clean_timestamps
from google import genai
from google.genai import types
from .prompts import SYSTEM

DEFAULT_TIMEOUT_MS = 600_000
TRANSIENT_STATUS_CODES = {408, 429, 500, 502, 503, 504}
MAX_TRANSIENT_ATTEMPTS = 3

def quota_delay(detail, attempt):
    # Gemini RetryInfo or the human-readable equivalent. Never retry early.
    hint = re.search(r"(?:retry in|retryDelay[\x22']?\s*:\s*[\x22']?)\s*(\d+(?:\.\d+)?)s", detail, re.I)
    return max(30 * 2 ** (attempt - 1), float(hint[1]) + 1 if hint else 0)


class Gemini:
    def __init__(self, model):
        key = os.getenv('GEMINI_API_KEY')
        if not key:
            raise ValueError('Set GEMINI_API_KEY in .env using a free-tier Google AI Studio project. Do not paste it into chat.')
        self.model = model
        timeout_ms = int(os.getenv('GEMINI_TIMEOUT_MS', DEFAULT_TIMEOUT_MS))
        self.max_transient_attempts = MAX_TRANSIENT_ATTEMPTS
        self.client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=timeout_ms, retry_options=types.HttpRetryOptions(attempts=1)))
        self.usage = []
        self.request_count = 0

    def generate(self, prompt, schema, video_url=None, raw_path=None, repair_allowed=True, completion_retry=True, video_range=None, budget=None, attachment=None):
        # One request budget shared across retries and recursive repairs.
        budget = [6] if budget is None else budget
        parts = [types.Part(text=prompt)]
        if attachment:
            parts.insert(0,types.Part.from_bytes(mime_type=attachment[0],data=attachment[1]))
        if video_url:
            parts.insert(0, types.Part(file_data=types.FileData(file_uri=video_url),
                video_metadata=types.VideoMetadata(start_offset=f'{video_range[0]}s', end_offset=f'{video_range[1]}s') if video_range else None))
        max_attempts = getattr(self, 'max_transient_attempts', MAX_TRANSIENT_ATTEMPTS)
        response = None
        for attempt in range(1, max_attempts + 1):
            if budget[0] <= 0:
                raise RuntimeError("Gemini request budget exhausted")
            budget[0] -= 1
            self.request_count = getattr(self, "request_count", 0) + 1
            try:
                response = self.client.models.generate_content(
                    model=self.model, contents=types.Content(role='user', parts=parts),
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM,
                        thinking_config=(types.ThinkingConfig(thinking_level="LOW") if self.model.startswith("gemini-3") else None),
                        response_mime_type='application/json', response_json_schema=schema.model_json_schema(),
                        max_output_tokens=32768,
                    ),
                )
                break
            except Exception as exc:
                # Provider messages can contain request data; never dump credentials or payloads.
                code = getattr(exc, 'code', None)
                detail = str(getattr(exc, 'message', ''))
                is_daily_quota = code == 429 and any(x in detail.lower() for x in ('perday', 'per_day', 'per day'))
                is_transient = ((code in TRANSIENT_STATUS_CODES) or isinstance(exc, (TimeoutError, httpx.TimeoutException, httpx.NetworkError))) and not is_daily_quota
                if code == 429 and quota_delay(detail, attempt) > 120:
                    is_transient = False
                if is_transient and attempt < max_attempts and budget[0] > 0:
                    delay = quota_delay(detail, attempt) if code == 429 else 2 ** attempt
                    print(f'Transient Gemini error ({code or type(exc).__name__}); retrying in {delay}s ({attempt}/{max_attempts})', flush=True)
                    time.sleep(delay)
                    continue
                error = RuntimeError('Gemini daily quota reached (429).' if is_daily_quota else f'Gemini request failed ({code or type(exc).__name__}).')
                error.code = code
                error.detail = detail.replace(os.getenv('GEMINI_API_KEY', 'never-a-real-key'), '[REDACTED]')
                raise error from None
        self.usage.append(response.usage_metadata.model_dump(mode='json') if response.usage_metadata else {})
        if raw_path and response.text:
            Path(raw_path).write_text(response.text)
        finish = response.candidates[0].finish_reason if response.candidates else None
        if raw_path:
            Path(str(raw_path) + '.metadata.json').write_text(json.dumps({
                'finish_reason': str(finish), 'usage': self.usage[-1],
                'model': self.model, 'max_output_tokens': 32768,
            }, indent=2))
        retry_reason = None
        if finish == types.FinishReason.MAX_TOKENS:
            retry_reason = 'output token limit reached'
        elif finish != types.FinishReason.STOP:
            raise RuntimeError(f'Gemini did not finish normally: {finish}. Response was not accepted.')
        elif not response.text:
            retry_reason = 'empty response'
        else:
            try:
                payload = json.loads(response.text)
            except json.JSONDecodeError:
                retry_reason = 'incomplete or malformed JSON'
        if retry_reason:
            if not completion_retry:
                raise RuntimeError(f'Gemini did not finish after bounded retry: {retry_reason}')
            print(f'Retrying incomplete {schema.__name__}: {retry_reason} (one attempt)', flush=True)
            return self.generate(
                prompt + '\nYour previous response did not complete. Regenerate a COMPLETE compact JSON object. '
                'Use concise key points and avoid repeated explanations. Preserve all source evidence coverage; '
                'do not omit substantive material to shorten output. No Markdown or surrounding prose.',
                schema, video_url,
                str(raw_path) + '.retry.json' if raw_path else None,
                repair_allowed, False, video_range, budget, attachment)
        # Timestamp sanitation operates on JSON objects, not scalars/arrays.
        if not isinstance(payload, dict):
            if not completion_retry or budget[0] <= 0:
                raise ValueError("Expected a structured JSON object")
            return self.generate(prompt+"\nReturn a complete JSON object.", schema, video_url,
                                 str(raw_path)+".schema-retry.json" if raw_path else None,
                                 repair_allowed, False, video_range, budget, attachment)
        cleaned, warnings = clean_timestamps(payload)
        if warnings and repair_allowed and schema.__name__ == "LectureEvidence" and budget[0] > 0:
            print('Repairing invalid timestamps (one attempt)', flush=True)
            try:
                repaired = self.generate(
                    'Recheck the source video and correct ONLY invalid timestamps in this JSON. '
                    'Times must be seconds from start, with end > start and within duration. '
                    'Preserve all content and IDs. If timing cannot be verified, use null for span '
                    'or [] for spans and retain an uncertainty explanation. JSON:\n' + response.text,
                    schema, video_url,
                    str(raw_path) + '.repair.json' if raw_path else None, False, video_range=video_range, budget=budget, attachment=attachment)
                # A repair may change timing only. Never replace original teaching content.
                def without_timing(value):
                    if isinstance(value, dict):
                        return {k: without_timing(v) for k, v in value.items()
                                if k not in {"span", "spans", "uncertainty", "unexamined_or_unclear", "issues"}}
                    if isinstance(value, list):
                        return [without_timing(v) for v in value]
                    return value
                if without_timing(schema.model_validate(cleaned).model_dump(mode="json")) == without_timing(repaired.model_dump(mode="json")) and schema.__name__ == "LectureEvidence":
                    # Keep original uncertainty and gaps, which may contain important non-timing information.
                    repaired.unexamined_or_unclear.extend(schema.model_validate(cleaned).unexamined_or_unclear)
                    original = schema.model_validate(cleaned)
                    for e, before in zip(repaired.evidence, original.evidence):
                        if before.uncertainty:
                            e.uncertainty = before.uncertainty
                    return repaired
            except Exception as exc:
                if raw_path:
                    Path(str(raw_path) + '.repair-error.txt').write_text(type(exc).__name__)
                print('Timestamp repair unavailable; preserving content with timing warnings', flush=True)
        if warnings and raw_path:
            Path(str(raw_path) + '.warnings.json').write_text(json.dumps(warnings, indent=2))
        try:
            return schema.model_validate(cleaned)
        except ValueError:
            if not completion_retry or budget[0] <= 0:
                raise
            return self.generate(prompt + "\nReturn a complete object satisfying every field and type in the declared schema. "
                                 "Do not omit any substantive source content.", schema, video_url,
                                 str(raw_path)+".schema-retry.json" if raw_path else None,
                                 repair_allowed, False, video_range, budget, attachment)

    def close(self):
        self.client.close()
