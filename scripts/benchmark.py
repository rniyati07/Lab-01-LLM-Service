
"""Live streaming latency benchmark for the three LLM providers."""

import asyncio
import csv
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass, asdict
from pathlib import Path
from statistics import mean

from app.config import (
    PROVIDERS,
    CHAT_MAX_TOKENS,
    PROVIDER_TIMEOUT_SECONDS,
    FIRST_TOKEN_TIMEOUT_SECONDS,
    ProviderConfig,
)
from app.providers import stream_completion


# ============================================================
# Benchmark Configuration
# ============================================================

BASE_DIR = Path(__file__).resolve().parent.parent
RESULTS_DIR = BASE_DIR / "results"

REPETITIONS = 3
REQUEST_INTERVAL_SECONDS = 1

SYSTEM_PROMPT = (
    "You are a helpful AI assistant. "
    "Provide clear, accurate and concise answers."
)

PROMPTS = [
    {
        "id": "Q01",
        "category": "Factual",
        "text": (
            "What is the largest planet in our solar system? "
            "Answer in one sentence."
        ),
    },
    {
        "id": "Q02",
        "category": "Conceptual",
        "text": (
            "Explain the difference between supervised and "
            "unsupervised learning in three short sentences."
        ),
    },
    {
        "id": "Q03",
        "category": "Reasoning",
        "text": (
            "A product costs 800 rupees. A 15% discount "
            "is applied. Calculate the final price and "
            "briefly explain the calculation."
        ),
    },
]


# ============================================================
# Benchmark Result Structure
# ============================================================

@dataclass
class BenchmarkResult:
    provider: str
    model: str
    question_id: str
    category: str
    repetition: int
    status: str
    ttft_ms: float | None
    latency_ms: float
    chunks: int
    finish_reason: str | None
    error: str | None
    http_status: int | None


# ============================================================
# Individual Benchmark Request
# ============================================================

async def benchmark_request(
    provider: ProviderConfig,
    prompt: dict,
    repetition: int,
) -> BenchmarkResult:
    """Measure one direct streaming provider request."""

    messages = [
        {
            "role": "system",
            "content": SYSTEM_PROMPT,
        },
        {
            "role": "user",
            "content": prompt["text"],
        },
    ]

    loop = asyncio.get_running_loop()

    start = time.perf_counter()

    first_deadline = (
        loop.time() + FIRST_TOKEN_TIMEOUT_SECONDS
    )

    ttft_ms = None
    chunk_count = 0
    finish_reason = None
    has_text = False
    status = "failed"
    error = None
    http_status = None

    try:
        async with asyncio.timeout(
            PROVIDER_TIMEOUT_SECONDS
        ):

            async with AsyncExitStack() as stack:

                # Include connection setup in TTFT measurement.
                async with asyncio.timeout_at(first_deadline):

                    stream = await stack.enter_async_context(
                        stream_completion(
                            provider=provider,
                            messages=messages,
                            max_tokens=CHAT_MAX_TOKENS,
                        )
                    )

                iterator = stream.__aiter__()

                while True:

                    try:
                        if ttft_ms is None:

                            async with asyncio.timeout_at(
                                first_deadline
                            ):
                                chunk = await anext(iterator)

                        else:
                            chunk = await anext(iterator)

                    except StopAsyncIteration:
                        break

                    if not chunk.choices:
                        continue

                    choice = chunk.choices[0]

                    if choice.finish_reason:
                        finish_reason = choice.finish_reason

                    if (
                        finish_reason == "content_filter"
                        or getattr(choice.delta, "refusal", None)
                    ):
                        raise ValueError("Provider refusal")

                    content = choice.delta.content

                    if not content:
                        continue

                    if ttft_ms is None:
                        ttft_ms = (
                            time.perf_counter() - start
                        ) * 1000

                    chunk_count += 1

                    if content.strip():
                        has_text = True

        if not has_text:
            raise ValueError("Empty response")

        if finish_reason != "stop":
            raise ValueError("Incomplete response")

        status = "success"

    except asyncio.CancelledError:
        raise

    except Exception as exc:
        error = type(exc).__name__
        http_status = getattr(exc, "status_code", None)

    latency_ms = (
        time.perf_counter() - start
    ) * 1000

    return BenchmarkResult(
        provider=provider.name,
        model=provider.model,
        question_id=prompt["id"],
        category=prompt["category"],
        repetition=repetition,
        status=status,
        ttft_ms=(
            round(ttft_ms, 2)
            if ttft_ms is not None
            else None
        ),
        latency_ms=round(latency_ms, 2),
        chunks=chunk_count,
        finish_reason=finish_reason,
        error=error,
        http_status=http_status,
    )


# ============================================================
# Benchmark Summary
# ============================================================

def generate_summary(
    results: list[BenchmarkResult],
) -> list[dict]:
    """Aggregate successful latency measurements per provider."""

    summary = []

    for provider in PROVIDERS:

        attempts = [
            result
            for result in results
            if result.provider == provider.name
        ]

        successful = [
            result
            for result in attempts
            if result.status == "success"
        ]

        ttft_values = [
            result.ttft_ms
            for result in successful
            if result.ttft_ms is not None
        ]

        average_ttft = (
            round(mean(ttft_values), 2)
            if ttft_values
            else None
        )

        average_latency = (
            round(
                mean(
                    result.latency_ms
                    for result in successful
                ),
                2,
            )
            if successful
            else None
        )

        success_rate = (
            round(
                len(successful) / len(attempts) * 100,
                2,
            )
            if attempts
            else 0.0
        )

        summary.append(
            {
                "provider": provider.name,
                "model": provider.model,
                "attempts": len(attempts),
                "successful": len(successful),
                "failed": len(attempts) - len(successful),
                "avg_ttft_ms": average_ttft,
                "avg_latency_ms": average_latency,
                "success_rate_pct": success_rate,
            }
        )

    return summary


# ============================================================
# Markdown Comparison Table
# ============================================================

def format_latency(value: float | None) -> str:
    """Display unavailable measurements clearly."""

    return f"{value:.2f}" if value is not None else "N/A"


def build_markdown_table(summary: list[dict]) -> str:
    """Generate a README-ready model latency table."""

    lines = [
        "| Provider | Model | Successful | "
        "Avg TTFT (ms) | Avg Latency (ms) | Success Rate |",

        "|---|---|---:|---:|---:|---:|",
    ]

    for row in summary:

        lines.append(
            f"| {row['provider'].upper()} "
            f"| `{row['model']}` "
            f"| {row['successful']}/{row['attempts']} "
            f"| {format_latency(row['avg_ttft_ms'])} "
            f"| {format_latency(row['avg_latency_ms'])} "
            f"| {row['success_rate_pct']:.2f}% |"
        )

    return "\n".join(lines)


# ============================================================
# Save Benchmark Summary
# ============================================================

def save_summary(summary: list[dict]) -> None:
    """Save aggregated CSV and Markdown comparison results."""

    csv_path = RESULTS_DIR / "benchmark_summary.csv"

    with csv_path.open(
        "w",
        newline="",
        encoding="utf-8",
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=list(summary[0].keys()),
        )

        writer.writeheader()
        writer.writerows(summary)

    markdown_path = RESULTS_DIR / "latency_comparison.md"

    markdown_content = (
        "## Model Latency Comparison\n\n"
        + build_markdown_table(summary)
        + "\n\n"
        "Methodology: Three prompts, three repetitions per "
        "provider, sequential streaming requests. One warm-up "
        "request per provider was excluded. Cache and fallback "
        "were bypassed. Latency averages include successful "
        "requests only.\n"
    )

    markdown_path.write_text(
        markdown_content,
        encoding="utf-8",
    )


# ============================================================
# Main Benchmark Execution
# ============================================================

async def main():

    RESULTS_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    total = (
        len(PROVIDERS)
        * len(PROMPTS)
        * REPETITIONS
    )

    print("=" * 72)
    print("LAB 01 - LLM SERVICE LATENCY BENCHMARK")
    print("=" * 72)

    print(f"Providers         : {len(PROVIDERS)}")
    print(f"Prompts           : {len(PROMPTS)}")
    print(f"Repetitions       : {REPETITIONS}")
    print(f"Measured requests : {total}")
    print(f"Warm-up requests  : {len(PROVIDERS)}")
    print("Streaming         : Enabled")
    print("Cache / Fallback  : Bypassed")

    # --------------------------------------------------------
    # Warm-up requests (excluded from benchmark results)
    # --------------------------------------------------------

    print("\n[WARM-UP]")

    warmup_prompt = {
        "id": "W00",
        "category": "Warm-up",
        "text": "Reply with exactly one word: Ready.",
    }

    for provider in PROVIDERS:

        result = await benchmark_request(
            provider,
            warmup_prompt,
            repetition=0,
        )

        print(
            f"{provider.name.upper():8} | "
            f"{result.status.upper():7} | "
            f"{result.latency_ms:.2f} ms"
        )

        await asyncio.sleep(REQUEST_INTERVAL_SECONDS)

    # --------------------------------------------------------
    # Measured requests
    # --------------------------------------------------------

    print("\n[MEASURED REQUESTS]")

    results = []
    completed = 0

    results_path = RESULTS_DIR / "benchmark_results.csv"

    with results_path.open(
        "w",
        newline="",
        encoding="utf-8",
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=list(
                BenchmarkResult.__dataclass_fields__
            ),
        )

        writer.writeheader()

        # Interleave providers to reduce ordering bias.
        for repetition in range(1, REPETITIONS + 1):

            for prompt in PROMPTS:

                for provider in PROVIDERS:

                    result = await benchmark_request(
                        provider,
                        prompt,
                        repetition,
                    )

                    results.append(result)

                    writer.writerow(asdict(result))
                    file.flush()

                    completed += 1

                    print(
                        f"[{completed:02}/{total}] "
                        f"{provider.name.upper():8} | "
                        f"{prompt['id']} | "
                        f"Run {repetition} | "
                        f"{result.status.upper():7} | "
                        f"TTFT: "
                        f"{format_latency(result.ttft_ms)} ms | "
                        f"Total: "
                        f"{result.latency_ms:.2f} ms",
                        flush=True,
                    )

                    if result.error:
                        print(
                            f"  Error: {result.error} | "
                            f"HTTP: {result.http_status} | "
                            f"Finish: {result.finish_reason}"
                        )

                    await asyncio.sleep(
                        REQUEST_INTERVAL_SECONDS
                    )

    # --------------------------------------------------------
    # Generate comparison results
    # --------------------------------------------------------

    summary = generate_summary(results)
    save_summary(summary)

    successful = sum(
        result.status == "success"
        for result in results
    )

    print("\n" + "=" * 72)
    print("BENCHMARK SUMMARY")
    print("=" * 72)

    print(
        f"{'Provider':<10}"
        f"{'Success':>10}"
        f"{'TTFT (ms)':>15}"
        f"{'Latency (ms)':>18}"
        f"{'Rate':>12}"
    )

    print("-" * 65)

    for row in summary:

        success_count = (
            f"{row['successful']}/{row['attempts']}"
        )

        success_rate = (
            f"{row['success_rate_pct']:.2f}%"
        )

        print(
            f"{row['provider'].upper():<10}"
            f"{success_count:>10}"
            f"{format_latency(row['avg_ttft_ms']):>15}"
            f"{format_latency(row['avg_latency_ms']):>18}"
            f"{success_rate:>12}"
        )

    print("-" * 65)

    print(f"Total measured requests : {len(results)}")
    print(f"Successful requests     : {successful}")
    print(f"Failed requests         : {len(results) - successful}")

    print("\nGenerated files:")
    print("  results/benchmark_results.csv")
    print("  results/benchmark_summary.csv")
    print("  results/latency_comparison.md")

    print("\nBenchmark execution completed.")


if __name__ == "__main__":
    asyncio.run(main())
