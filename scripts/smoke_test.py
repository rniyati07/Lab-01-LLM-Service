
"""Live connectivity and streaming tests for all LLM providers."""

import asyncio
import time

from app.config import PROVIDERS, PROVIDER_TIMEOUT_SECONDS
from app.providers import complete, stream_completion

# This script is an opt-in live probe, outside the offline pytest suite.
__test__ = False


MESSAGES = [
    {
        "role": "user",
        "content": (
            "What is the largest planet in our solar system? "
            "Reply with only the planet's name."
        ),
    }
]

EXPECTED_ANSWER = "jupiter"
MAX_TEST_TOKENS = 512


def is_correct(text: str) -> bool:
    """Check the expected factual response."""
    return text.strip().rstrip(".!").lower() == EXPECTED_ANSWER


def report_error(exc: Exception) -> None:
    """Report failures without exposing sensitive information."""
    status_code = getattr(exc, "status_code", None)

    print(f"  Status       : FAILED")
    print(f"  Error type   : {type(exc).__name__}")

    if status_code is not None:
        print(f"  HTTP status  : {status_code}")


async def test_completion(provider) -> bool:
    """Test a standard non-streaming completion."""

    print("\n[NON-STREAMING TEST]")
    start = time.perf_counter()

    try:
        async with asyncio.timeout(PROVIDER_TIMEOUT_SECONDS):
            response = await complete(
                provider=provider,
                messages=MESSAGES,
                max_tokens=MAX_TEST_TOKENS,
            )

        elapsed = time.perf_counter() - start

        choice = response.choices[0]
        answer = (choice.message.content or "").strip()

        passed = (
            is_correct(answer)
            and choice.finish_reason == "stop"
        )

        print(f"  Response     : {answer or '(empty)'}")
        print(f"  Latency      : {elapsed:.3f} seconds")
        print(f"  Finish reason: {choice.finish_reason}")
        print(f"  Status       : {'PASSED' if passed else 'FAILED'}")

        return passed

    except Exception as exc:
        report_error(exc)
        return False


async def test_streaming(provider) -> bool:
    """Test genuine incremental streaming from the provider."""

    print("\n[STREAMING TEST]")

    start = time.perf_counter()
    first_token_time = None
    chunks = []
    finish_reason = None

    try:
        async with asyncio.timeout(PROVIDER_TIMEOUT_SECONDS):
            async with stream_completion(
                provider=provider,
                messages=MESSAGES,
                max_tokens=MAX_TEST_TOKENS,
            ) as stream:

                async for chunk in stream:
                    if not chunk.choices:
                        continue

                    choice = chunk.choices[0]
                    content = choice.delta.content

                    if choice.finish_reason:
                        finish_reason = choice.finish_reason

                    if content:
                        if first_token_time is None:
                            first_token_time = time.perf_counter()

                        chunks.append(content)

        elapsed = time.perf_counter() - start
        answer = "".join(chunks).strip()

        passed = (
            is_correct(answer)
            and first_token_time is not None
            and finish_reason == "stop"
        )

        print(f"  Response     : {answer or '(empty)'}")

        if first_token_time is not None:
            ttft = first_token_time - start
            print(f"  TTFT         : {ttft:.3f} seconds")
        else:
            print("  TTFT         : N/A")

        print(f"  Total latency: {elapsed:.3f} seconds")
        print(f"  Text chunks  : {len(chunks)}")
        print(f"  Finish reason: {finish_reason}")
        print(f"  Status       : {'PASSED' if passed else 'FAILED'}")

        return passed

    except Exception as exc:
        report_error(exc)
        return False


async def main() -> int:
    """Run both connectivity tests for every provider."""

    print("=" * 60)
    print("LAB 01 - LLM SERVICE")
    print("PHASE 2: PROVIDER CONNECTIVITY TEST")
    print("=" * 60)

    results = []

    for provider in PROVIDERS:
        print("\n" + "-" * 60)
        print(f"Provider : {provider.name.upper()}")
        print(f"Model    : {provider.model}")
        print("-" * 60)

        completion_passed = await test_completion(provider)
        streaming_passed = await test_streaming(provider)

        results.append(
            (
                provider.name.upper(),
                completion_passed,
                streaming_passed,
            )
        )

    print("\n" + "=" * 60)
    print("CONNECTIVITY TEST SUMMARY")
    print("=" * 60)

    print(f"{'PROVIDER':<12}{'COMPLETION':<16}{'STREAMING':<16}")

    for name, completion, streaming in results:
        print(
            f"{name:<12}"
            f"{'PASS' if completion else 'FAIL':<16}"
            f"{'PASS' if streaming else 'FAIL':<16}"
        )

    total = len(results) * 2
    passed = sum(int(c) + int(s) for _, c, s in results)

    print("-" * 60)
    print(f"Tests passed: {passed}/{total}")
    print(f"Overall status: {'PASSED' if passed == total else 'FAILED'}")
    print("=" * 60)

    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
