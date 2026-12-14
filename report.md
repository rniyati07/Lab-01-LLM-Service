# M2 – RAG Evaluation Report

## 1. Evaluation setup

The railway passenger-information corpus contains 16 PDFs, 32 reviewed pages and 155 chunks. The golden dataset contains 30 questions: 12 normal-text, 6 table-based, 6 scanned-document and 6 unanswerable questions. The final retrieval stack uses Cloudflare Qwen3 Embedding 0.6B (1,024 dimensions), BM25, reciprocal rank fusion (RRF), and Cloudflare BGE Reranker Base. Gemini Flash-Lite handles generation and question rewriting; Groq GPT-OSS 20B is the independent judge where deterministic grading is insufficient. The evaluator disables answer caching during measurement.

The experiments add one retrieval or answering component at a time. The final configuration uses a relevance threshold of 0.15 and an updated prompt requesting answers to every part of a question, including evidence-supported calculations.

## 2. Measured results

| Configuration | Top-5 source-page retrieval | Expected citation | Correct answers | Correct abstention | False gate rejection | Citation failures | Errors |
|---|---:|---:|---:|---:|---:|---:|---:|
| Vector-only baseline | 23/24 | 20/24 | 25/30 | 5/6 | 0/24 | 1 | 4 |
| + Hybrid retrieval | 23/24 | 21/24 | 27/30 | 6/6 | 0/24 | 2 | 2 |
| + Reranking | 22/24 | 21/24 | 27/30 | 6/6 | 0/24 | 3 | 3 |
| + Question rewriting | 24/24 | 22/24 | 28/30 | 6/6 | 0/24 | 2 | 1 |
| + Gate (initial: 0.84769380) | 24/24 | 18/24 | 23/30 | 6/6 | 5/24 | 1 | 0 |
| **Final (gate: 0.15; revised prompt)** | **24/24** | **20/24** | **25/30** | **6/6** | **0/24** | **4** | **3** |

The final configuration achieved **83.33% answer correctness**, **100% top-five retrieval** and **100% correct abstention** on this dataset. Relative to the vector-only baseline, retrieval improved from 95.83% to 100%, abstention improved from 83.33% to 100%, and correctness and expected citation rate were unchanged. The ungated rewritten variant achieved the highest measured correctness (93.33%). The final gate is retained to avoid generation for sufficiently low-relevance requests, not because it maximizes answer accuracy. Citation failures include invalid grounded output and answered cases missing the expected source-page; an error can overlap with a citation failure.

## 3. Latency, token usage and estimated cost

| Configuration | Median (s) | p95 (s) | Recorded input tokens/Q | Recorded output tokens/Q | Partial priced USD/Q | Calls priced |
|---|---:|---:|---:|---:|---:|---:|
| Baseline | 2.185 | 6.149 | 1,449.3 | 137.8 | 0.000641 | 77/77 |
| Hybrid | 2.118 | 7.494 | 1,678.0 | 145.8 | 0.000724 | 81/81 |
| Reranked | 2.964 | 3.893 | 1,823.9 | 147.4 | 0.000782 | 81/170 |
| Rewritten | 2.846 | 7.523 | 1,828.7 | 154.1 | 0.000787 | 89/179 |
| Initial improved | 2.645 | 3.793 | 1,151.6 | 121.2 | 0.000520 | 74/164 |
| **Final improved** | **2.649** | **7.879** | **1,502.6** | **144.8** | **0.000678** | **82/172** |

Latency includes retrieval, generation and pipeline retries, but excludes judging and pacing. p95 uses the nearest-rank method. Compared with baseline, final median latency increased by 0.464 s and p95 increased by 1.730 s. Provider rate limiting and transient failures affect timing and correctness comparisons.

Paid estimates use the evaluator's recorded uncached rates (USD per million tokens):

| Model | Input | Output | Pricing reference |
|---|---:|---:|---|
| Cloudflare Qwen3 Embedding 0.6B | $0.0118 | — | [Model pricing](https://developers.cloudflare.com/workers-ai/models/qwen3-embedding-0.6b/) |
| Cloudflare BGE Reranker Base | $0.00311 | — | [Model pricing](https://developers.cloudflare.com/workers-ai/models/bge-reranker-base/) |
| Gemini Flash-Lite | $0.30 | $2.50 | [Standard pricing](https://ai.google.dev/gemini-api/docs/pricing#gemini-3.5-flash-lite) |
| Groq GPT-OSS 20B | $0.17 | $0.36 | [Model pricing](https://console.groq.com/docs/model/openai/gpt-oss-20b) |

These are estimates based on the original evaluator's recorded usage, including judging where captured, not actual billing. The evaluator did not capture usage for many calls in the reranked variants (including Cloudflare token metadata). The final estimate covers 82 of 172 recorded calls; missing usage must not be treated as zero cost. A complete paid-cost comparison is therefore unavailable. Free-tier APIs were intended for the experiments; actual billed charges were not independently verified.

## 4. Relevance gate calibration and retest

The initial threshold of 0.84769380 was selected by maximizing balanced gate accuracy on 12 calibration questions (10 answerable and 2 unanswerable). It rejected both calibration unanswerable questions and two answerable questions. The initial 18 held-out cases achieved 14/18 correctness, 4/4 correct abstention and 3/14 false gate rejections. The 12 calibration cases also occur in the 30-question headline evaluation.

Inspection of the recorded rewritten-stage scores motivated a lower threshold of 0.15. A retrospective sweep predicted zero false gate rejections and direct rejection of five of six unanswerable questions; the remaining question could reach grounded generation. A nine-question targeted retest then confirmed:

| Metric | Initial improved (same selected cases) | Retest at 0.15 |
|---|---:|---:|
| Correct answers | 2/9 | 6/9 |
| False gate rejection | 5/8 | 0/8 |
| Correct abstention | 1/1 | 1/1 |

The retest recorded 8/8 top-five retrieval, 6/8 expected citations, two citation failures, two errors, median latency 3.124 s and p95 5.192 s. Four previously gate-rejected questions (`text-02`, `text-09`, `text-12`, `table-04`) became correct. The final 30-question run at 0.15, after the prompt revision, confirmed 0/24 false gate rejections and 6/6 correct abstentions. The final threshold was selected using observed golden-set results, so the final scores are in-sample and do not establish independent generalization. The last run changed both threshold and prompt relative to the initial improved variant, so its accuracy change cannot be attributed solely to either change.

## 5. Failure analysis and attempted fixes

| Case | Observed failure | Attempted fix and outcome |
|---|---|---|
| `text-02`, `text-09`, `text-12`, `table-04` | Relevant evidence retrieved, but high gate threshold rejected answerable questions. | Lowered threshold to 0.15; all four became correct in the targeted retest and remained correct in the final run. |
| `table-06` | Initial gate rejection; then invalid grounded output despite correct retrieval. | Lower threshold admitted the question, but grounding validation still rejected the output in both retests. Strict citation checks were retained. Exact invalid-output cause was not captured. |
| `scan-04` | Answer stated the chart-preparation interval but omitted the requested calculated time. | Revised the answer prompt to request all parts and evidence-supported calculations. Final automated evaluation still marked the case incorrect. |
| `text-01` | Targeted retest produced a correct-looking, correctly cited RAC answer, but Groq judging failed. | Re-evaluated in the final run; automated grading still marked it incorrect, without a judge error. Manual assessment of the earlier response is separate from automated scoring. |
| `text-06` | Correct answer but citation differed from the golden source. | Question rewriting recovered the expected page in top five. The final answer remained correct, but the expected citation was missing. Alternative-source validity has not been independently established. |

The final run also rejected invalid grounded output for `scan-01` and `text-04`. All five final incorrect cases remain counted as failures. Gemini HTTP 429/503 responses and a Groq judge failure occurred across experiments; bounded retries recovered some calls. No failed cases were removed from denominators. The strict grounding validator was not relaxed to improve scores.

## 6. GitHub Actions verification

| Validation | Score | Result | Workflow run |
|---|---:|---|---|
| Initial validation | 7/10 (70%) | Passed | [Run 49314138500](https://github.com/rniyati07/Lab-01-LLM-Service/actions/runs/49314138500) |
| Controlled prompt regression | 2/10 (20%) | Correctly rejected by CI | [Run 49314524863](https://github.com/rniyati07/Lab-01-LLM-Service/actions/runs/49314524863) |
| Restored configuration | 7/10 (70%) | Passed | [Run 49314885476](https://github.com/rniyati07/Lab-01-LLM-Service/actions/runs/49314885476) |

All three runs passed 138 backend tests. Nine frontend tests passed locally. On the isolated regression branch, the temporary prompt always abstained and the evaluator exited 1 after scoring all ten questions without execution errors. Restoring the working prompt brought the score back to the 70% threshold.

## 7. Reproducibility and limitations

Raw evidence is retained locally under `data/parsed/evaluation/`:

| Run | Directory (contains `cases.jsonl`) |
|---|---|
| Initial 10-question pilot | `20261213T172817070006Z` |
| Five-stage evaluation and initial calibration | `20261213T173049381121Z` |
| Nine-question threshold retest | `20261213T174841775300Z` |
| Final 30-question evaluation | `20261213T180226980702Z` |

The initial pilot scored 6/10, and the first ten cases in the final full run scored 9/10. Those figures come from the recorded evaluation experiments. The Actions results above come from separate runs of the ten-question CI command (`python eval.py --n 10 --min-score 0.70`).

The project owner confirmed on 14 December 2026 that the reviewed railway excerpts may be processed through Cloudflare, Gemini, and Groq for the GitHub Actions evaluation. The repository variable `RAG_SOURCE_USE_CONFIRMED=true` records that confirmation and the workflow still checks it before scoring. This confirmation covers CI processing. Public redistribution of source documents or raw evidence requires its own authorization.

**Conclusion:** The final configuration matches baseline answer correctness while improving retrieval and abstention on the golden dataset. Lowering the relevance threshold eliminated the initial gate's false rejections. The CI runs verified enforcement of the 70% score threshold. Citation accuracy, generation reliability, incomplete usage accounting, and the lack of independent validation remain limitations.
