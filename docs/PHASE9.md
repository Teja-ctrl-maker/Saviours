# Phase 9 · Offline knowledge and retrieval

All enterprise data is synthetic. The embedding model is a locally cached public BGE small English v1.5 ONNX checkpoint. The process never contacts Gmail, Railway or an LLM. All upstream SQLite files are attached read-only. Use from the Saviours project root.

## Setup and execution

The tested host uses Python 3.14, NumPy 2.4.6, packaging and ONNX Runtime 1.32.0. Use an isolated Python environment if those packages are unavailable. The model and FAISS runtime are local under the ignored .runtime directory. To provision a fresh checkout after building Phase 2–8, use PowerShell.

```powershell
New-Item -ItemType Directory -Force .runtime/phase9 | Out-Null
python -m pip install --target .runtime/phase9 --no-deps faiss-cpu==1.16.1 tokenizers==0.22.2
$url='https://huggingface.co/BAAI/bge-small-en-v1.5/resolve/5c38ec7c405ec4b44b94cc5a9bb96e735b38267a'
curl.exe -fsSL "$url/tokenizer.json" -o .runtime/phase9/tokenizer.json
curl.exe -fsSL "$url/onnx/model.onnx" -o .runtime/phase9/model.onnx
python backend/sourcing_demo/scripts/phase9.py
python backend/sourcing_demo/scripts/phase9.py --verify
python backend/sourcing_demo/scripts/phase9.py --trace INC-HIST-006423/1
python backend/sourcing_demo/scripts/phase9.py --search INC-HIST-006423/1 "Which penalties apply to late delivery?"
python -m unittest discover -s tests -p test_phase9.py
```

The default build stages all four batches and publishes only after source, integrity and output checks. The optional --repeat mode compares a fresh rebuild against the saved artifact hashes on the same runtime. CPU inference takes several minutes. Model and tokenizer checksums are pinned in check_model.

## Batches 1 and 2

The entity and relationship tables support joins and traversal, including corporate ownership, site geography, order lines, production and downstream customer impact. Contexts bind the version to the exact order and agreement. Facts carry source references and availability dates. Undated graph edges are discovery metadata only. Never use an unfiltered graph export as historical evidence. The terms table includes supplier names and common aliases. Ambiguous words such as exposure need clarification.

The searchable corpus includes agreement clauses, amendments, messages through intake, attachments, PO headers, derived inventory snapshots, quote revisions, policy rules and restricted summaries. Other structured records remain in SQL. Clause sections point to their parent, page and references. Each short natural passage fits within 512 tokens. No arbitrary sliding window is needed. Known dates and exact document versions restrict retrieval. Titles and bodies are hashed together. The retrieval unit for an amendment is limited to the named order and includes its status.

Numeric strings and changing identifiers are normalized only in semantic inputs. Distinct inputs share an embedding across matching passages. Use the untouched text, FTS or SQL for exact values. Vectors use 384 float32 components, normalized first-token pooling and cosine similarity via FAISS IndexFlatIP. Retriever filters to eligible case passages before searching. It builds a small FTS5 table and a FAISS subset to keep other users' documents out of the ranking. Two top-20 lists use reciprocal rank fusion with constant 60. An explicit clause number takes priority. The global FTS index is for local data inspection.

This offline reader assumes an already authorized internal case. Operations and legal users see internal evidence. Finance and procurement can additionally see quotes. Audit summaries are excluded from all search roles. The local files themselves contain restricted simulation data. Do not expose the raw database to a client or treat role strings as authentication.

Retrieval scores measure agreement with a clause template for nine prompts on each of 32 test agreements. Recall counts the expected section within the first five or ten results. MRR@10 averages reciprocal rank with zero for a miss. These tests do not measure generated answers or human judgment.

## Batch 3 · Answers and scenarios

Questions and answer_keys use independent IDs for each generated prompt instance and its matching reference row. There are 56 target fields or operations, including two inventory scenarios. The 40 introduction and request combinations describe wording variation. A large row count does not imply as many independent intents. The reasoning table records reproducible lookup and calculation checkpoints. Calculations and citations are evaluator data. References identify a business record or calculation. For verification use its original versioned source, including the underlying daily balances for shortage questions. Monetary amounts use integer INR paise. Benefit is projected, never collected.

For each day compute the nonnegative excess of disrupted shortage over baseline shortage. Then take the maximum across days. Subtracting separate maxima can miss the entire problem, as in INC-HIST-000056. The published calculation matches Phase 6 targets. The inventory scenarios change opening stock by ten units or add 10% cumulative demand rounded up to whole material units, holding supply fixed. They calculate a revised peak and first shortage only. They do not authorize a new purchase. Repricing separately increases aggregate freight by 20% rounded to paise, with other costs and trial probabilities fixed. Revised ranks only compare reviewable plans within the original budget. Existing blocks and holds remain in force. These are bounded sensitivity tests, not full rescheduling or supplier reoptimization.

## Batch 4 · Conversations and evaluation

Use benchmark_inputs for the 1,000 review candidates, with answer_keys and evaluation_labels available only to the evaluator. The labels are programmatic and pending independent human review. Challenge prompts cover twenty failure types including stale approvals, ambiguous requests and untrusted email instructions. Turn histories consist of eight related prompts per version. Keep turn_keys, challenge_keys, citations, answers and workflow outcomes outside model input. The corpus and benchmark do not train a model or measure ChatGPT accuracy.

Choose one split strategy for an experiment. The temporal split is inherited from the Phase 8 incident day. Holdouts independently group suppliers, agreement revisions and connected incident-event components into train/test partitions. Shared events use transitive closure so indirectly related orders stay together. Wording holdout reserves the last two phrasings of eight and excludes fixed what-if prompts. Holdout folds are separate experiments. Do not combine them as though all isolation conditions held simultaneously. The stored evaluation examples are English templates, not independent human language samples.

## Checkpoint

Batches 9A–D, 9E–H, 9I–L and 9M–P passed their source and consistency checks. Inspect outputs/phase9/validation.json for artifact hashes, counts and retrieval scores. The false peak subtraction and an initial question insertion column mismatch were corrected before publication. Next development awaits approval.
