# Training & Data Preprocessing Pipeline

This folder contains the scripts and Google Colab notebooks used to preprocess the manually annotated Reddit comments, filter for Russia–Ukraine war relevance, build the v1 and v2 datasets, and train/evaluate models for propaganda technique classification.

## Labels

1. **Name Calling / Ad Hominem**
2. **Appeal to Fear / Catastrophizing**
3. **Whataboutism / Distraction**
4. **Neutral / Non-propaganda**

---

## 1. Data Preprocessing & Filtering Scripts

### `step1_preprocess_all_topics.py` — Chat-format & Hugging Face preprocessing
Converts `annotations/annotators/*.jsonl` + `annotations/sample.json` (falling back to `cache/*.sqlite`) into chat-format prompts that mirror what human annotators saw in the app:
- **System message:** task instructions + the 4 label definitions from `annotations/labels.json`.
- **User message:** subreddit, post title, clipped post text (800 chars), up to 4 preceding thread comments (600 chars each, closest to the target comment), and the target comment.
- **Assistant message:** exact label name.
- **Cleaning & privacy:** double HTML-unescaping, whitespace normalization, and per-example username anonymization (`User A`, `User B`, …) so models learn from text rather than author names.
- **Splits:** stratified `train` / `val` / `test` (pilot items kept strictly in `train`; annotator disagreements isolated in `disagreements.jsonl`).
- **Hugging Face exports (`hf/`):** `messages/`, `prompt_completion/`, `text/` (Qwen ChatML), `alpaca/`, `meta/`, and `labels.json`.

Output: `data/v1_all_topics/`

```bash
.venv/bin/python training/step1_preprocess_all_topics.py --unlabelled 50
```

### `step2_filter_war_only_v1.py` — Russia–Ukraine war topic filter (v1)
Because general subreddits (`r/AskARussian`, `r/russia`, `r/geopolitics`, `r/NonCredibleDefense`, `r/CredibleDefense`) also contain off-topic discussions, this script filters both labelled and unlabelled data to Russia–Ukraine conflict threads:
- Keeps all threads from dedicated war subreddits (`r/UkrainianConflict`, `r/UkraineRussiaReport`) and threads matching conflict-specific keywords/entities while rejecting historical WWII/Cold War posts.
- **Labelled comments:** 210 total → **132 kept** (86 `train`, 12 `val`, 28 `test`, 6 `disagreements`; also saved together in `all_labeled_v1_war_only.jsonl`), **78 dropped** (logged in `dropped_offtopic_v1.jsonl`).
- **Unlabelled comments:** draws strictly war-related comments (post-title match required) into `unlabelled.jsonl`.

Output: `data/v1_war_only/`

```bash
.venv/bin/python training/step2_filter_war_only_v1.py --unlabelled 50
```

### `step3_build_balanced_v2.py` — Balanced v2 dataset + 50/50 before/after unlabelled set
Integrates the extra annotations (`annotations/train_extra.jsonl`, `annotations/test_extra.jsonl`) through both `step2_filter_war_only_v1.py` and `step1_preprocess_all_topics.py`, concatenates them with `data/v1_war_only/`, balances `train`, and draws a 50/50 before/after invasion unlabelled batch:

- **Extra annotations filtered:**
  - `train_extra.jsonl` (95) → **86 kept**, 9 dropped
  - `test_extra.jsonl` (36) → **31 kept**, 5 dropped
  - Dropped items saved to `data/v2_war_only_balanced/dropped_offtopic_extra.jsonl`.
- **v2 splits (`data/v2_war_only_balanced/`):**

| Split | Total | Neutral | Name Calling | Whataboutism | Appeal to Fear | Notes |
|---|---:|---:|---:|---:|---:|---|
| `train.jsonl` | **111** | 30 | 35 | 24 | 22 | Balanced (Neutral stratified-downsampled from 91 → 30, zero duplicates) |
| `train_unbalanced_v1_plus_extra.jsonl` | **172** | 91 | 35 | 24 | 22 | Full unbalanced concatenation (kept for reference) |
| `val.jsonl` | **12** | 8 | 2 | 1 | 1 | Unchanged from v1 for fair comparison |
| `test.jsonl` | **59** | 46 | 9 | 3 | 1 | v1 test (28) + filtered `test_extra` (31), natural distribution |

- **Balanced unlabelled set (`data/v2_war_only_balanced/unlabelled.jsonl`):** **1,000** strictly Russia–Ukraine war comments:
  - **500 `before` `2022-02-24`** (71–72 per subreddit across the 7 pre-invasion subreddits; `r/UkraineRussiaReport` had 0 pre-invasion comments).
  - **500 `after` `2022-02-24`** (62–63 per subreddit across all 8 subreddits).
- Also exports clean Hugging Face / Qwen ChatML files to `data/v2_war_only_balanced/hf/` and full counts to `data/v2_war_only_balanced/stats.json`.

```bash
.venv/bin/python training/step3_build_balanced_v2.py --unlabelled-per-period 500
```

---

## 2. Google Colab Notebooks (RQ1 Model Comparison)

All three notebooks read the exact same `train.jsonl`, `val.jsonl`, `test.jsonl`, and `unlabelled.jsonl` from Google Drive (`MyDrive/nlp-lora/data/`) and write outputs in the same format (`val_preds.json`, `test_preds.json`, `unlabelled_preds.jsonl`, `to_check.csv`) for direct comparison:

| Notebook | Model | Context | Hardware | Notes |
|---|---|---|---|---|
| `lora_colab.ipynb` | `Qwen/Qwen2.5-7B-Instruct` (4-bit QLoRA) | Full thread context | T4 / L4 GPU | Completion-only loss; predicts via log-probability scoring over the 4 label names to produce calibrated probabilities and uncertainty margins. |
| `deberta_colab.ipynb` | `microsoft/deberta-v3-base` | Sequence pair `(comment, context)` | T4 / L4 GPU | `truncation="only_second"` keeps the target comment intact; pure `fp32` to avoid DeBERTa-v3 mixed-precision gradient explosion; selects best epoch by val macro-F1. |
| `tfidf_no_context_colab.ipynb` | TF-IDF + Logistic Regression | **Comment only** (no context) | CPU (seconds) | Strips subreddit/title/parent thread and `User A:` prefix; tunes n-grams, `min_df`, `C`, and `class_weight` on `val`; prints top predictive n-grams per class. |

### Running v2 in Colab
1. Upload `train.jsonl`, `val.jsonl`, `test.jsonl`, and `unlabelled.jsonl` from `data/v2_war_only_balanced/` to Google Drive (`MyDrive/nlp-lora/data/`).
2. Open the notebook in Google Colab and set a new `RUN_NAME` (e.g. `"qwen7b-r16-v2"`).
3. Because `data/v2_war_only_balanced/train.jsonl` is already balanced (22–35 per class), you can set `OVERSAMPLE = False` (or keep `MIN_PER_LABEL = 35`).
4. Run all cells — results and predictions are saved to `MyDrive/nlp-lora/runs/<RUN_NAME>/`.
