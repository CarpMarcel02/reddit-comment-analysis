# Propaganda Detection in Russia–Ukraine War Reddit Discussions

**Authors:** Carp Marcel & Antonio Bekesi · **Course:** NLP2 (Master, Year 2)  
**Study Period:** February 24, 2021 – February 24, 2023 (1 year before and 1 year after the full-scale invasion)  
**Final Presentation Report:** [`Research_Report_Propaganda_Reddit_Final.pdf`](Research_Report_Propaganda_Reddit_Final.pdf)

We detect four comment-level propaganda techniques adapted from *SemEval-2020 Task 11* across **8 Pushshift Reddit communities** (23.35M indexed comments):
1. **Name Calling / Ad Hominem** — personal attacks, derogatory labels, "us vs. them" framing
2. **Appeal to Fear / Catastrophizing** — panic, apocalyptic scenarios (WW3 / nuclear escalation), exaggerated urgency
3. **Whataboutism / Distraction** — deflecting criticism by pointing at others or sowing baseless doubt
4. **Neutral / Non-propaganda** — factual reporting, reasoned opinions, genuine questions, non-attacking humour

---

## Key Results Summary

- **Human Inter-Annotator Agreement:** 210 initial war-era comments annotated by Marcel (142) and Antonio (138) using our custom **Archive Viewer** web app. On 70 shared comments: **90.0% exact agreement**, **Cohen's $\kappa = 0.7644$** (*Substantial Agreement*).
- **RQ1 — Model Comparison (v1 $n=28$ & v2 $n=59$ held-out test sets):**
  - **Qwen2.5-7B-Instruct (4-bit QLoRA, with thread context)** clearly outperforms both baselines: **0.780 Accuracy**, **0.621 Macro-F1**, **0.798 Weighted-F1**, **$\kappa = 0.509$** on the expanded v2 test set (vs. TF-IDF no-context `0.428` Macro-F1 / $\kappa = 0.172$, and DeBERTa-v3 `0.219` Macro-F1 / $\kappa = 0.000$).
  - Active learning (v1 → v2) unlocked `Whataboutism` detection for Qwen (**`0.00 → 0.57` F1**).
- **RQ2 — Moderation Effect ($N = 1{,}000$, Qwen v2):** Strictly moderated analytical controls (`r/CredibleDefense` 6.7%, `r/geopolitics` 9.6% → **8.2%**) exhibit **2.5× less propaganda** than partisan war communities (**20.0%**, peaking at `r/AskARussian` 23.7% and `r/ukraine` 23.3%; $\chi^2 = 18.18, p = 2.01 \times 10^{-5}$).
- **RQ3 — Before vs. After Feb 24, 2022 ($N = 1{,}000$, 500/500 balanced):** Overall propaganda rose from **14.6% → 17.4%** (5 of 7 pre-existing subreddits increased; **Appeal to Fear nearly doubled** `1.4% → 2.6%`, **Name Calling +23.5%**; aggregate $\chi^2 = 1.26, p = 0.262$).
- **RQ4 — Sarcasm Robustness (`r/NonCredibleDefense`):** TF-IDF drops **15.5 pp** on satirical `r/NonCredibleDefense` (`50.0%` vs. `65.5%`), whereas Qwen2.5-7B drops only **3.2 pp** (`75.0%` vs. `78.2%`) with unchanged prediction confidence (`0.880` vs. `0.880`).
- **Engagement Analysis (H4, $N = 1{,}000$, Qwen v2):** Neutral comments earn significantly higher scores than Propaganda (median **3.0 vs. 2.0**, Mann–Whitney $p = 0.0136$; Kruskal–Wallis $p = 0.0284$). Propaganda is **1.6× more likely to be downvoted** (`score ≤ 0`: **17.5% vs. 10.8%**, $p = 0.0242$), driven by `Whataboutism` (`26.9% ≤ 0`) and `Name Calling` (`12.3%` negative, `7.0%` controversial), while `Appeal to Fear` escapes downvoting (median `3.5`, `0%` negative).

---

## Repository Structure

```text
reddit-comment-analysis/
├── Research_Report_Propaganda_Reddit_Final.pdf   # Final 8-page presentation PDF (all RQs + plots)
├── README.md                                     # Project overview (this file)
├── app.py                                        # Local Archive Viewer web server (http://127.0.0.1:8000)
├── requirements.txt                              # Core app dependency (zstandard)
│
├── backend/                                      # Python backend: .zst streaming, SQLite indexer, API
│   ├── server.py, indexer.py, queries.py, zst_reader.py
│   ├── annotations.py, sampling.py, trainset.py, testset.py
├── frontend/                                     # Vanilla HTML/CSS/JS UI for Archive Viewer
│
├── annotations/                                  # Human gold annotations (committed to Git)
│   ├── labels.json                               # Shared 4-class codebook
│   ├── sample.json                               # Seeded stratified sample (pilot / shared / individual)
│   ├── annotators/                               # Conflict-free per-annotator logs (marcel.jsonl, antonio.jsonl)
│   ├── train_extra.jsonl, test_extra.jsonl       # Active-learning v2 extra annotations
│
├── data/                                         # Preprocessed chat & Hugging Face datasets
│   ├── v1_all_topics/                            # Step 1 output: unfiltered annotations
│   ├── v1_war_only/                              # Step 2 output: Russia–Ukraine war-only v1 (train 86 / val 12 / test 28)
│   └── v2_war_only_balanced/                     # Step 3 output: final v2 (train 172, train_balanced 111, val 12, test 59, unlabelled 1,000)
│
├── training/                                     # Full ML pipeline, notebooks, results & PDF builder
│   ├── README.md                                 # Detailed training & evaluation documentation
│   ├── scripts/
│   │   ├── step1_preprocess_all_topics.py        # Chat prompt formatting, cleaning & username anonymization
│   │   ├── step2_filter_war_only_v1.py           # Russia–Ukraine conflict filter + WWII exclusion
│   │   ├── step3_build_balanced_v2.py            # v1 + active-learning merge + 500/500 before/after unlabelled draw
│   │   ├── analyze_engagement_and_results.py     # RQ1–RQ4 stats, Qwen v2 engagement tests & 6 plots
│   │   └── build_report_pdf.py                   # Compiles Research_Report_Propaganda_Reddit_Final.pdf
│   ├── notebooks/
│   │   ├── qwen_qlora_colab.ipynb                # Qwen2.5-7B-Instruct 4-bit QLoRA (Colab T4/L4)
│   │   ├── deberta_colab.ipynb                   # DeBERTa-v3-base sequence-pair baseline (Colab GPU)
│   │   └── tfidf_no_context_colab.ipynb          # TF-IDF + Logistic Regression no-context baseline (CPU)
│   ├── results/
│   │   ├── v1/{tfidf, deberta, qwen_qlora}/      # v1 validation/test/unlabelled predictions & configs
│   │   └── v2/{tfidf, deberta, qwen_qlora}/      # v2 predictions + qwen_qlora/engagement/ (CSVs, JSON, 6 plots)
│   └── report/report.tex                         # LaTeX source for the final presentation report
│
├── Training/, TrainingStep/                      # Active-learning queue & split locks read by the web app UI
├── docs/                                         # Project context, subreddit list & annotation figures
├── subreddits24/                                 # (gitignored) Pushshift .zst archives
└── cache/                                        # (gitignored) Local SQLite indexes built via the app
```

---

## Quick Start

### 1. Run the Archive Viewer Web App (Annotation & Exploration)
```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py                      # http://127.0.0.1:8000
```
Put the `.zst` Pushshift archives in `subreddits24/` and click **Index** on each subreddit in the UI. Each annotator writes to their own file under `annotations/annotators/`, avoiding Git merge conflicts.

### 2. Reproduce Data Preprocessing & Filtering
```bash
.venv/bin/python training/scripts/step1_preprocess_all_topics.py --unlabelled 50
.venv/bin/python training/scripts/step2_filter_war_only_v1.py --unlabelled 50
.venv/bin/python training/scripts/step3_build_balanced_v2.py --unlabelled-per-period 500
```

### 3. Train Models in Google Colab
Upload `train.jsonl`, `val.jsonl`, `test.jsonl`, and `unlabelled.jsonl` from `data/v2_war_only_balanced/` to Google Drive (`MyDrive/nlp-lora/data/`) and run any notebook in `training/notebooks/`. See [`training/README.md`](training/README.md) for full details.

### 4. Reproduce Engagement Analysis, Plots & Final PDF
```bash
python3 training/scripts/analyze_engagement_and_results.py
python3 training/scripts/build_report_pdf.py
```
Full methodology and design decisions are also documented in [`docs/PROJECT_CONTEXT.md`](docs/PROJECT_CONTEXT.md).
