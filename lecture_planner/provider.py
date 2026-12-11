import os
from google import genai
from google.genai import types
from .prompts import SYSTEM

class Gemini:
    def __init__(self, model):
        key = os.getenv('GEMINI_API_KEY')
        if not key:
            raise ValueError('Set GEMINI_API_KEY in .env using a free-tier Google AI Studio project. Do not paste it into chat.')
        self.model = model
        self.client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=180_000, retry_options=types.HttpRetryOptions(attempts=1)))
        self.usage = []

    def generate(self, prompt, schema, video_url=None):
        parts = [types.Part(text=prompt)]
        if video_url:
            parts.insert(0, types.Part(file_data=types.FileData(file_uri=video_url)))
        try:
            response = self.client.models.generate_content(
                model=self.model, contents=types.Content(role='user', parts=parts),
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM, temperature=0.2,
                    response_mime_type='application/json', response_schema=schema,
                    max_output_tokens=24000,
                ),
            )
        except Exception as exc:
            # Provider messages can contain request data; never dump credentials or payloads.
            code = getattr(exc, 'code', None)
            raise RuntimeError(f'Gemini request failed ({code or type(exc).__name__}). Check model access, public video availability, free-tier quota and connectivity. No paid fallback or automatic retry was attempted.') from None
        self.usage.append(response.usage_metadata.model_dump(mode='json') if response.usage_metadata else {})
        if not response.candidates or response.candidates[0].finish_reason != types.FinishReason.STOP:
            raise RuntimeError('Gemini did not finish normally (blocked/truncated response). Use a shorter lecture or retry later.')
        if not response.text:
            raise RuntimeError('Gemini returned no structured content')
        return schema.model_validate_json(response.text)

    def close(self):
        self.client.close()
