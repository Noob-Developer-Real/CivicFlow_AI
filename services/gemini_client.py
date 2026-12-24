import os
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError


def _generate(prompt):
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("Gemini is not configured")

    from google import genai

    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model=os.getenv("GEMINI_MODEL", "gemini-2.0-flash"),
        contents=prompt,
        config={"response_mime_type": "application/json"},
    )
    if not response.text:
        raise ValueError("Gemini returned an empty response")
    return response.text


def call_gemini(prompt):
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("Gemini is not configured")

    timeout = float(os.getenv("GEMINI_TIMEOUT_SECONDS", "5"))
    executor = ThreadPoolExecutor(max_workers=1)
    future = executor.submit(_generate, prompt)
    try:
        return future.result(timeout=timeout)
    except FutureTimeoutError as error:
        future.cancel()
        raise TimeoutError("Gemini request timed out") from error
    finally:
        executor.shutdown(wait=False, cancel_futures=True)