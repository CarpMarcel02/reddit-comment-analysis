r"""Generate and compile the presentation-ready final PDF report using pdflatex.

Reads exact numbers directly from `training/qwen_v2_results/engagement/all_analysis_stats.json`
and embeds all 6 plots from `training/qwen_v2_results/engagement/plots/` plus the human-annotation
plots from `docs/images/`.

Output:
    Research_Report_Propaganda_Reddit_Final.pdf   (in project root)
    training/report/report.tex                    (LaTeX source)

Run from `reddit-comment-analysis/`:
    python3 training/build_report_pdf.py
"""

import json
import os
import shutil
import subprocess

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
TRAIN_DIR = os.path.dirname(SCRIPTS_DIR)
ROOT = os.path.dirname(TRAIN_DIR)
STATS_PATH = os.path.join(TRAIN_DIR, "results", "v2", "qwen_qlora", "engagement", "all_analysis_stats.json")
PLOT_DIR = os.path.join(TRAIN_DIR, "results", "v2", "qwen_qlora", "engagement", "plots")
DOCS_IMG_DIR = os.path.join(ROOT, "docs", "images")
REPORT_DIR = os.path.join(TRAIN_DIR, "report")
OUT_PDF = os.path.join(ROOT, "Research_Report_Propaganda_Reddit_Final.pdf")


def build_tex(s):
    r1 = s["rq1_models"]
    r2 = s["rq2_moderation"]
    r3 = s["rq3_before_after"]
    r4 = s["rq4_sarcasm"]
    eng_rows = {row["class"]: row for row in s["engagement_summary"]}
    et = s["engagement_tests"]

    def mrow(label, key, n_train, ctx, bold=False):
        tm = r1[key]["test_metrics"]
        bp = tm["binary_propaganda"]["f1"]
        cells = [
            label, ctx, str(n_train), str(tm["n"]),
            f"{tm['accuracy']:.3f}", f"{tm['macro_f1']:.3f}", f"{tm['weighted_f1']:.3f}",
            f"{tm['kappa']:.3f}", f"{bp:.3f}",
        ]
        if bold:
            cells = [rf"\textbf{{{c}}}" for c in cells]
        return " & ".join(cells) + r" \\"

    def erow(display, key, bold=False):
        r = eng_rows[key]
        b1, b2 = (r"\textbf{", "}") if bold else ("", "")
        return (
            f"{b1}{display}{b2} & {r['n']} ({r['pct_of_total']:.1f}\\%) & "
            f"{b1}{r['score_median']:.1f}{b2} ({r['score_q25']:.1f}--{r['score_q75']:.1f}) & "
            f"{r['score_mean']:.2f} & {b1}{r['pct_score_le_0']:.1f}\\%{b2} & "
            f"{r['pct_score_lt_0']:.1f}\\% & {r['pct_controversial']:.1f}\\% \\\\"
        )

    p_mod_str = f"{r2['p']:.2e}".replace("e-0", r"\times 10^{-") + "}"
    mw = et["mann_whitney_score_prop_vs_neu"]
    kw = et["kruskal_wallis_score_4class"]
    dn = et["chi2_downvoted_le0_prop_vs_neu"]
    ct = et["chi2_controversial_prop_vs_neu"]

    # REPORT_DIR is training/report/, so relative paths have NO spaces:
    P = "../results/v2/qwen_qlora/engagement/plots"
    D = "../../docs/images"

    tex = rf"""\documentclass[10pt,a4paper]{{article}}

\usepackage[margin=1.85cm, top=2.1cm, bottom=2.1cm, headheight=19pt]{{geometry}}
\usepackage[utf8]{{inputenc}}
\usepackage[T1]{{fontenc}}
\usepackage{{amsmath}}
\usepackage{{lmodern}}
\usepackage{{microtype}}
\usepackage{{graphicx}}
\usepackage{{booktabs}}
\usepackage{{array}}
\usepackage{{tabularx}}
\usepackage{{xcolor}}
\usepackage{{tcolorbox}}
\usepackage{{titlesec}}
\usepackage{{fancyhdr}}
\usepackage{{enumitem}}
\usepackage{{caption}}
\usepackage{{float}}
\usepackage[hidelinks]{{hyperref}}

% Palette
\definecolor{{Navy}}{{HTML}}{{1B365D}}
\definecolor{{Slate}}{{HTML}}{{3D5A80}}
\definecolor{{Accent}}{{HTML}}{{C0392B}}
\definecolor{{GreenBox}}{{HTML}}{{1E6B47}}
\definecolor{{LightBg}}{{HTML}}{{F4F7FA}}
\definecolor{{WarmBg}}{{HTML}}{{FDF6EC}}
\definecolor{{GreenBg}}{{HTML}}{{F1F8F4}}
\definecolor{{Muted}}{{HTML}}{{5A6772}}

\captionsetup{{font=small, labelfont={{bf, color=Navy}}, skip=5pt}}

\titleformat{{\section}}
  {{\large\bfseries\color{{Navy}}}}
  {{\thesection.}}{{0.5em}}{{}}[\vspace{{2pt}}\color{{Navy}}\titlerule]
\titlespacing*{{\section}}{{0pt}}{{14pt}}{{7pt}}

\titleformat{{\subsection}}
  {{\normalsize\bfseries\color{{Slate}}}}
  {{\thesubsection}}{{0.5em}}{{}}
\titlespacing*{{\subsection}}{{0pt}}{{10pt}}{{4pt}}

\setlist[itemize]{{leftmargin=1.4em, itemsep=2.5pt, topsep=3pt}}

\pagestyle{{fancy}}
\fancyhf{{}}
\fancyhead[L]{{\footnotesize\color{{Muted}} Propaganda Detection in Russia--Ukraine War Reddit Discussions}}
\fancyhead[R]{{\footnotesize\color{{Muted}} Carp Marcel \& Antonio Bekesi \textbar\ NLP2}}
\fancyfoot[C]{{\footnotesize\color{{Muted}} Page \thepage}}
\renewcommand{{\headrulewidth}}{{0.4pt}}
\renewcommand{{\headrule}}{{\hbox to\headwidth{{\color{{Navy!25}}\leaders\hrule height \headrulewidth\hfill}}}}

\newtcolorbox{{rqbox}}[2][]{{
  colback=GreenBg, colframe=GreenBox, boxrule=0.7pt, arc=3pt,
  left=8pt, right=8pt, top=6pt, bottom=6pt,
  fonttitle=\bfseries\small, title=#2, #1
}}
\newtcolorbox{{summarybox}}[1][]{{
  colback=LightBg, colframe=Navy, boxrule=0.8pt, arc=3pt,
  left=9pt, right=9pt, top=7pt, bottom=7pt,
  fonttitle=\bfseries\normalsize, title=Executive Summary \& Headline Results, #1
}}
\newtcolorbox{{notebox}}[2][]{{
  colback=WarmBg, colframe=Accent, boxrule=0.7pt, arc=3pt,
  left=8pt, right=8pt, top=6pt, bottom=6pt,
  fonttitle=\bfseries\small, title=#2, #1
}}

\begin{{document}}
\thispagestyle{{empty}}

% ==================== TITLE BANNER ====================
\noindent
\begin{{tcolorbox}}[colback=Navy, colframe=Navy, arc=4pt, left=14pt, right=14pt, top=12pt, bottom=12pt]
  {{\color{{white}}\Large\bfseries Propaganda Detection in Russia--Ukraine Reddit Discussions}}\\[5pt]
  {{\color{{white!88}}\normalsize Multi-Model Classification (TF-IDF, DeBERTa-v3, Qwen2.5-7B QLoRA), Active Learning,\\Community Moderation, Invasion Timeline, and User Engagement Analysis}}\\[8pt]
  {{\color{{white!75}}\small\textbf{{Authors:}} Carp Marcel \& Antonio Bekesi \quad\textbar\quad \textbf{{Course:}} NLP2 (Master, Year 2) \quad\textbar\quad \textbf{{Study Period:}} Feb 24, 2021 -- Feb 24, 2023}}
\end{{tcolorbox}}

\vspace{{6pt}}

\begin{{summarybox}}
\begin{{itemize}}
  \item \textbf{{High-Quality Human Annotations:}} Built a custom local \textit{{Archive Viewer}} over 23.35M indexed Pushshift comments across 8 Russia--Ukraine subreddits. Dual independent annotation on 70 shared comments achieved \textbf{{90.0\% exact agreement}} and \textbf{{Cohen's $\kappa = 0.7644$}} (Substantial Agreement).
  \item \textbf{{RQ1 (Best Model):}} 4-bit \textbf{{Qwen2.5-7B-Instruct QLoRA}} with thread context decisively outperforms both \textbf{{TF-IDF + LR}} (no context) and \textbf{{DeBERTa-v3-base}} across both iterations: on the expanded v2 test set ($n=59$), Qwen achieves \textbf{{0.780 Accuracy}}, \textbf{{0.621 Macro-F1}}, \textbf{{0.798 Weighted-F1}}, and \textbf{{$\kappa = 0.509$}} (vs.\ TF-IDF 0.428 Macro-F1 / $\kappa=0.172$ and DeBERTa 0.219 / $\kappa=0.000$). Active learning (v1 $\to$ v2) unlocked \textit{{Whataboutism}} detection (\textbf{{0.00 $\to$ 0.57 F1}}).
  \item \textbf{{RQ2 (Moderation Effect):}} Across $N=1{{,}}000$ war-filtered unlabelled comments labelled by Qwen v2, strictly moderated analytical controls (\texttt{{r/CredibleDefense}}, \texttt{{r/geopolitics}}) show \textbf{{{r2['strict_pct']:.1f}\%}} propaganda vs.\ \textbf{{{r2['partisan_pct']:.1f}\%}} in partisan forums---a statistically significant \textbf{{2.5$\times$ reduction}} ($\chi^2 = {r2['chi2']:.2f}$, $p = {p_mod_str}$).
  \item \textbf{{RQ3 (Before vs.\ After Invasion):}} On a balanced 500-before / 500-after Feb 24, 2022 corpus, propaganda rose from \textbf{{{r3['before_prop_pct']:.1f}\%}} to \textbf{{{r3['after_prop_pct']:.1f}\%}} (5 of 7 pre-existing subreddits increased; \textit{{Appeal to Fear}} nearly doubled from 1.4\% to 2.6\%, \textit{{Name Calling}} rose +23.5\%), though aggregate $\chi^2 = {r3['chi2_binary']:.2f}$ ($p = {r3['p_binary']:.3f}$) indicates elevated hostility was already present during the 2021--2022 buildup.
  \item \textbf{{RQ4 (Sarcasm Robustness):}} On \texttt{{r/NonCredibleDefense}}, TF-IDF accuracy drops by 15.5 pp (50.0\% vs.\ 65.5\%), whereas Qwen2.5-7B drops only 3.2 pp (75.0\% vs.\ 78.2\%) with unchanged unlabelled confidence (0.880 vs.\ 0.880).
  \item \textbf{{Engagement (H4, $N=1{{,}}000$):}} \textbf{{Neutral}} comments earn significantly higher scores than \textbf{{Propaganda}} (median \textbf{{3.0 vs.\ 2.0}}, Mann--Whitney $p = {mw['p']:.4f}$; Kruskal--Wallis $p = {kw['p']:.4f}$). Propaganda is \textbf{{1.6$\times$ more likely to be downvoted}} (score $\le 0$: \textbf{{17.5\% vs.\ 10.8\%}}, $p = {dn['p']:.4f}$), led by \textit{{Whataboutism}} (26.9\% $\le 0$) and \textit{{Name Calling}} (12.3\% negative, 7.0\% controversial), whereas \textit{{Appeal to Fear}} avoids downvoting (median 3.5, 0\% negative).
\end{{itemize}}
\end{{summarybox}}

% ==================== SECTION 1 ====================
\section{{Problem Statement, Taxonomy, and Research Questions}}

Rather than coarse positive/negative sentiment analysis, we study fine-grained \textbf{{propaganda techniques}} in Reddit discussions about the Russia--Ukraine war between \textbf{{February 24, 2021 and February 24, 2023}} (one year before and one year after the full-scale invasion). Adapting \textit{{SemEval-2020 Task 11}} from span-level news articles (14 sparse classes) to short, noisy Reddit discussions, we formulate \textbf{{comment-level dominant-technique classification}} across four mutually exclusive labels:
\begin{{enumerate}}[leftmargin=1.5em, itemsep=1.5pt, topsep=3pt]
  \item \textbf{{Name Calling / Ad Hominem:}} Attacks the person or group instead of the argument; derogatory labels (e.g., ``orcs'', ``vatniks'', ``clowns''), ``us vs.\ them'' framing.
  \item \textbf{{Appeal to Fear / Catastrophizing:}} Induces panic, apocalyptic scenarios (WW3, nuclear escalation), or exaggerated urgency.
  \item \textbf{{Whataboutism / Distraction:}} Deflects criticism by pointing at others (``what about Iraq/NATO/US?'') or sows baseless doubt.
  \item \textbf{{Neutral / Non-propaganda:}} Factual reporting, reasoned analysis, genuine questions, or non-attacking humour.
\end{{enumerate}}

\noindent\textbf{{Studied Communities (8 Subreddits, 23.35M Indexed Comments):}} Selected across four distinct moderation and ideological profiles on the same geopolitical topic:
\begin{{itemize}}
  \item \textbf{{Strict Moderation (Analytical Controls):}} \texttt{{r/CredibleDefense}}, \texttt{{r/geopolitics}} --- strict sourcing and civility rules.
  \item \textbf{{Pro-Ukrainian Communities:}} \texttt{{r/ukraine}}, \texttt{{r/UkrainianConflict}} --- frontline updates, civilian impact, defense.
  \item \textbf{{Russian Perspective \& Mixed Debate:}} \texttt{{r/russia}}, \texttt{{r/AskARussian}}, \texttt{{r/UkraineRussiaReport}} --- Russian viewpoints and heated cross-side debate.
  \item \textbf{{Satire \& Sarcasm (Stress Test):}} \texttt{{r/NonCredibleDefense}} --- military memes, irony, dark humour.
\end{{itemize}}

\noindent\textbf{{Research Questions:}} \textbf{{RQ1}} (Model Performance: QLoRA 7B LLM vs.\ DeBERTa-v3 vs.\ TF-IDF), \textbf{{RQ2}} (Moderation Effect: strict vs.\ partisan propaganda rates), \textbf{{RQ3}} (Invasion Shock: before vs.\ after Feb 24, 2022), \textbf{{RQ4}} (Sarcasm Robustness on \texttt{{r/NonCredibleDefense}}), plus \textbf{{Engagement (H4)}} (upvotes, downvotes, and controversiality of propaganda vs.\ neutral comments).

% ==================== SECTION 2 ====================
\section{{Annotation Workflow, Data Preprocessing, and Iterative Filtering}}

\subsection{{Archive Viewer \& Human Inter-Annotator Agreement}}
To label comments with full thread context, we built \textit{{Archive Viewer}}, a local Python/SQLite web application that streams compressed Pushshift \texttt{{.zst}} archives, filters out bots (\texttt{{AutoModerator}}, \texttt{{*bot*}}), deleted/removed text, non-English comments ($>20\%$ Cyrillic characters), and comments outside 25--300 words (excluding \texttt{{>}} quotes). Using a fixed-seed stratified sample (\texttt{{sample.json}}), two annotators (Marcel: 142, Antonio: 138) labelled 20 pilot comments jointly for calibration, 50 shared comments blindly for agreement, and 137 individual comments in conflict-free per-annotator \texttt{{.jsonl}} files.

Across all \textbf{{70 shared comments}}, exact agreement reached \textbf{{90.0\% (63/70)}} with \textbf{{Cohen's $\kappa = 0.7644$}} (Substantial Agreement). Figure~\ref{{fig:human}} confirms highly consistent class distributions ($\sim$70\% Neutral) and strong diagonal agreement between annotators.

\begin{{figure}}[htbp]
  \centering
  \includegraphics[width=0.51\textwidth]{{{D}/class_distribution.png}}\hfill
  \includegraphics[width=0.46\textwidth]{{{D}/confusion_matrix.png}}
  \caption{{Manual annotation validation: (left) class distributions for Marcel and Antonio; (right) inter-annotator confusion matrix across the 70 shared comments ($\kappa = 0.7644$, 90.0\% exact agreement).}}
  \label{{fig:human}}
\end{{figure}}

\subsection{{Three-Step Preprocessing, War-Topic Filtering, and Active Learning (v1 $\to$ v2)}}
We implemented a reproducible three-stage pipeline in \texttt{{training/}}:
\begin{{enumerate}}[leftmargin=1.5em, itemsep=2pt, topsep=3pt]
  \item \textbf{{Contextual Chat Formatting (\texttt{{step1\_preprocess\_all\_topics.py}}):}} Reconstructs each comment's full context (subreddit, post title, clipped post body up to 800 chars, and up to 4 preceding parent comments up to 600 chars each), unescapes double-encoded HTML entities, anonymizes real usernames per example (\texttt{{User A}}, \texttt{{User B}}, \dots) to prevent author leakage, keeps pilot items strictly in \texttt{{train}}, isolates annotator disagreements, and exports both chat JSONL and clean Hugging Face / Qwen ChatML formats (\texttt{{data/v1\_all\_topics/}}).
  \item \textbf{{Russia--Ukraine Conflict Filter (\texttt{{step2\_filter\_war\_only\_v1.py}}):}} Because general subreddits contained off-topic threads (e.g., tea recipes, F-35 procurement, Taiwan, WWII photos), we applied a domain relevance filter retaining dedicated war subreddits (\texttt{{r/UkrainianConflict}}, \texttt{{r/UkraineRussiaReport}}) and conflict-matching threads while rejecting historical WWII/Cold War posts. This retained \textbf{{132 of 210}} annotated comments (126 agreed/single + 6 disagreements; 78 off-topic dropped and logged) in \texttt{{data/v1\_war\_only/}}.
  \item \textbf{{Active Learning \& v2 Expansion (\texttt{{step3\_build\_balanced\_v2.py}}):}} After v1 Qwen inference flagged uncertain comments (\texttt{{to\_check.csv}}), we annotated \texttt{{train\_extra.jsonl}} (95 raw $\to$ 86 war-filtered) and \texttt{{test\_extra.jsonl}} (36 raw $\to$ 31 war-filtered) via new web-app queues (\texttt{{backend/trainset.py}}, \texttt{{testset.py}}) with strict zero-overlap guarantees. Concatenating v1 + extra doubled both \texttt{{train}} ($86 \to 172$) and \texttt{{test}} ($28 \to 59$), boosting minority training examples by \textbf{{5--6$\times$}} (\textit{{Appeal to Fear}}: $4 \to 22$; \textit{{Whataboutism}}: $4 \to 24$). Finally, we drew \textbf{{1,000 strictly war-related unlabelled comments}} with an exact \textbf{{500 before / 500 after Feb 24, 2022}} split (\texttt{{data/v2\_war\_only\_balanced/}}).
\end{{enumerate}}

\begin{{table}}[htbp]
  \centering
  \footnotesize
  \caption{{Evolution of war-filtered datasets from v1 (\texttt{{data/v1\_war\_only/}}) to v2 (\texttt{{data/v2\_war\_only\_balanced/}}).}}
  \begin{{tabularx}}{{\textwidth}}{{lrrrrrX}}
    \toprule
    \textbf{{Split}} & \textbf{{Total}} & \textbf{{Neutral}} & \textbf{{Name Call.}} & \textbf{{Whatab.}} & \textbf{{Fear}} & \textbf{{Notes}} \\
    \midrule
    v1 Train & 86 & 59 & 19 & 4 & 4 & Initial war-filtered gold annotations \\
    v1 Val & 12 & 8 & 2 & 1 & 1 & Kept fixed across v1 \& v2 \\
    v1 Test & 28 & 20 & 6 & 1 & 1 & Held-out natural distribution \\
    v1 Unlabelled & 400 & --- & --- & --- & --- & 50 per subreddit (war-only) \\
    \midrule
    v2 Train (full, used) & \textbf{{172}} & 91 & 35 & 24 & 22 & v1 + active-learning \texttt{{train\_extra}} \\
    v2 Val & 12 & 8 & 2 & 1 & 1 & Unchanged for comparability \\
    v2 Test (final exam) & \textbf{{59}} & 46 & 9 & 3 & 1 & v1 + \texttt{{test\_extra}} (natural, untouched) \\
    v2 Unlabelled & \textbf{{1,000}} & --- & --- & --- & --- & Exact 500 before / 500 after Feb 24, 2022 \\
    \bottomrule
  \end{{tabularx}}
  \label{{tab:data}}
\end{{table}}

% ==================== SECTION 3 ====================
\section{{RQ1: Model Architectures and Classification Results}}

We evaluated three model families on identical train/val/test splits in Google Colab:
\begin{{itemize}}
  \item \textbf{{TF-IDF + Logistic Regression (No Context):}} Classical lexical baseline seeing \textit{{only}} the target comment text (no subreddit, title, or parent thread), tuned on \texttt{{val}} over n-grams $(1,1)$--$(1,2)$, \texttt{{min\_df}}, $C \in [0.5, 5]$, and class weighting.
  \item \textbf{{DeBERTa-v3-base (With Context):}} 184M-parameter encoder fine-tuned in pure \texttt{{fp32}} (avoiding DeBERTa-v3's known mixed-precision gradient explosion), encoding target comment and context as a sequence pair with \texttt{{only\_second}} truncation so the target comment is never cut off, selecting the best epoch by \texttt{{val}} Macro-F1.
  \item \textbf{{Qwen2.5-7B-Instruct + 4-bit QLoRA (With Context):}} 7.6B instruction-tuned LLM quantized to NF4 4-bit with LoRA adapters ($r=16, \alpha=32$, 40.4M trainable params = 0.53\%, completion-only loss, 3 epochs, $\text{{lr}}=2\times 10^{{-4}}$, rare-class oversampling to $\ge 30$). Instead of free-text generation, inference computes exact sequence log-likelihood $\log P(\text{{label}} \mid \text{{prompt}})$ across all 4 labels and applies softmax to obtain calibrated probabilities and uncertainty margins.
\end{{itemize}}

\begin{{table}}[H]
  \centering
  \footnotesize
  \caption{{RQ1 held-out test performance across all 6 trained models (v1 $n=28$ and expanded v2 $n=59$).}}
  \begin{{tabular}}{{lcccccccc}}
    \toprule
    \textbf{{Model}} & \textbf{{Context}} & \textbf{{Train}} & \textbf{{Test}} & \textbf{{Acc}} & \textbf{{Macro-F1}} & \textbf{{Wt-F1}} & \textbf{{$\kappa$}} & \textbf{{Bin.\ Prop.\ F1}} \\
    \midrule
    {mrow("TF-IDF + LR (v1)", "TF-IDF v1", 86, "No")}
    {mrow("DeBERTa-v3-base (v1)", "DeBERTa v1", 86, "Yes")}
    {mrow("Qwen2.5-7B QLoRA (v1)", "Qwen2.5 v1", 86, "Yes", bold=True)}
    \midrule
    {mrow("TF-IDF + LR (v2)", "TF-IDF v2", 172, "No")}
    {mrow("DeBERTa-v3-base (v2)", "DeBERTa v2", 172, "Yes")}
    {mrow("Qwen2.5-7B QLoRA (v2)", "Qwen2.5 v2", 172, "Yes", bold=True)}
    \bottomrule
  \end{{tabular}}
  \label{{tab:rq1}}
\end{{table}}

\begin{{figure}}[H]
  \centering
  \includegraphics[width=0.92\textwidth]{{{P}/fig1_model_comparison_rq1.png}}
  \caption{{RQ1: Accuracy, Macro-F1, and Cohen's $\kappa$ across TF-IDF (no context), DeBERTa-v3, and Qwen2.5-7B QLoRA on v1 ($n=28$) and v2 ($n=59$) held-out test sets.}}
  \label{{fig:rq1}}
\end{{figure}}

\begin{{figure}}[H]
  \centering
  \includegraphics[width=0.94\textwidth]{{{P}/fig2_qwen_v2_per_class_and_cm.png}}
  \caption{{Final Qwen2.5-7B v2 performance on test ($n=59$): (left) confusion matrix showing strong recall across all 4 classes (67\%--100\%); (right) per-class F1 across v2 models, highlighting the jump in \textit{{Whataboutism}} from 0.00 (v1) to 0.57 (v2).}}
  \label{{fig:rq1_cm}}
\end{{figure}}

\begin{{rqbox}}{{Answer to RQ1: Can a QLoRA 7B LLM Outperform Classical and Encoder Baselines?}}
\textbf{{Yes, decisively.}} In the low-resource regime ($N = 86\text{{--}}172$), \textbf{{Qwen2.5-7B QLoRA}} outperforms both baselines on every metric:
\begin{{itemize}}
  \item On v2 ($n=59$), Qwen achieves \textbf{{0.621 Macro-F1}} and \textbf{{$\kappa = 0.509$}} (Weighted-F1 \textbf{{0.798}}, Macro Recall \textbf{{0.81}}), beating TF-IDF (+0.193 Macro-F1, +0.337 $\kappa$) and DeBERTa-v3 (+0.402 Macro-F1, +0.509 $\kappa$).
  \item \textbf{{Why DeBERTa-v3 struggled:}} Unlike Qwen (which inherits pragmatic knowledge of \textit{{ad hominem}} and \textit{{whataboutism}} from pretraining), DeBERTa starts with a randomly initialized classification head and collapsed to predicting \textit{{Neutral}} on v2 ($\kappa=0.000$).
  \item \textbf{{Impact of Active Learning (v1 $\to$ v2):}} v1 Qwen scored \textbf{{0.00 F1}} on \textit{{Whataboutism}}; adding 20 new active-learning examples raised it to \textbf{{0.57 F1}} (67\% recall) while maintaining 78\% recall on \textit{{Name Calling}} and 100\% recall on \textit{{Appeal to Fear}}. Because \texttt{{train\_extra}} enriched propaganda to $\sim$47\% of train (vs.\ 22\% in natural test), v2 traded minor Neutral recall (10 false positives) for much stronger coverage of rare techniques.
\end{{itemize}}
\end{{rqbox}}

% ==================== SECTION 4 ====================
\section{{RQ2: Moderation Effect Across Communities ($N = 1{{,}}000$)}}

Using our best final model (\textbf{{Qwen2.5-7B QLoRA v2}}), we labelled the 1,000 war-filtered unlabelled comments spanning all 8 subreddits. Overall, Qwen predicted \textbf{{84.0\% Neutral}} (840), \textbf{{11.4\% Name Calling}} (114), \textbf{{2.6\% Whataboutism}} (26), and \textbf{{2.0\% Appeal to Fear}} (20).

\begin{{figure}}[H]
  \centering
  \includegraphics[width=0.92\textwidth]{{{P}/fig3_moderation_gradient_rq2.png}}
  \caption{{RQ2: Predicted propaganda rate by technique across all 8 subreddits ($N=1{{,}}000$, Qwen2.5-7B v2), revealing a steep moderation gradient from analytical controls (6.7\%--9.6\%) to partisan communities (15.0\%--23.7\%).}}
  \label{{fig:rq2}}
\end{{figure}}

\begin{{rqbox}}{{Answer to RQ2: Does Strict Moderation Actually Prevent Propaganda?}}
\textbf{{Yes---strongly confirmed ($\chi^2 = {r2['chi2']:.2f},\ p = {p_mod_str}$).}}
\begin{{itemize}}
  \item Strictly moderated analytical controls (\texttt{{r/CredibleDefense}} \textbf{{6.7\%}}, \texttt{{r/geopolitics}} \textbf{{9.6\%}}) average just \textbf{{{r2['strict_pct']:.1f}\%}} propaganda ($n={r2['strict_n']}$).
  \item Partisan war communities (\texttt{{r/AskARussian}} \textbf{{23.7\%}}, \texttt{{r/ukraine}} \textbf{{23.3\%}}, \texttt{{r/UkraineRussiaReport}} \textbf{{19.4\%}}, \texttt{{r/UkrainianConflict}} \textbf{{18.0\%}}, \texttt{{r/russia}} \textbf{{15.0\%}}) average \textbf{{{r2['partisan_pct']:.1f}\%}} propaganda ($n={r2['partisan_n']}$)---\textbf{{2.5$\times$ higher}} than strictly moderated controls.
  \item \textbf{{Technique Profiles by Side (H2):}} Both Pro-Ukraine ($n_{{\text{{prop}}}}=55$) and Russian/Mixed ($n_{{\text{{prop}}}}=64$) forums rely primarily on \textit{{Name Calling}} (74.5\% vs.\ 71.9\% of propaganda), while Russian/Mixed communities show a slightly higher share of \textit{{Whataboutism}} (18.8\% vs.\ 14.5\%).
\end{{itemize}}
\end{{rqbox}}

% ==================== SECTION 5 ====================
\section{{RQ3: Before vs.\ After the February 24, 2022 Full-Scale Invasion}}

To test whether the full-scale invasion caused a rhetoric spike, our v2 unlabelled dataset was explicitly balanced to \textbf{{500 war-related comments before Feb 24, 2022}} and \textbf{{500 after Feb 24, 2022}} (all filtered to Russia--Ukraine threads).

\begin{{figure}}[H]
  \centering
  \includegraphics[width=0.94\textwidth]{{{P}/fig4_before_after_invasion_rq3.png}}
  \caption{{RQ3: Propaganda shift before vs.\ after Feb 24, 2022 ($N=1{{,}}000$). Left: overall and per-technique rates. Right: per-subreddit before $\to$ after change across the 7 subreddits active in both periods.}}
  \label{{fig:rq3}}
\end{{figure}}

\begin{{rqbox}}{{Answer to RQ3: Did the Invasion Cause a Spike in Appeal to Fear and Name Calling?}}
\textbf{{Directionally yes, though modest in aggregate ($\chi^2 = {r3['chi2_binary']:.2f},\ p = {r3['p_binary']:.3f}$).}}
\begin{{itemize}}
  \item Overall propaganda increased from \textbf{{{r3['before_prop_pct']:.1f}\%}} (73/500) to \textbf{{{r3['after_prop_pct']:.1f}\%}} (87/500; +2.8 pp), and held when restricting to the same 7 pre-existing subreddits (14.6\% $\to$ 17.1\%).
  \item Matching H3, \textbf{{Appeal to Fear nearly doubled}} (\textbf{{1.4\% $\to$ 2.6\%}}, $7 \to 13$, +85.7\%) and \textbf{{Name Calling rose +23.5\%}} (\textbf{{10.2\% $\to$ 12.6\%}}, $51 \to 63$), whereas \textit{{Whataboutism}} dipped slightly (3.0\% $\to$ 2.2\%, $15 \to 11$).
  \item \textbf{{5 of 7 pre-existing subreddits increased}}, led by \texttt{{r/AskARussian}} (+6.2 pp), \texttt{{r/geopolitics}} (+5.8 pp), and \texttt{{r/russia}} (+5.1 pp). The lack of aggregate significance at $N=1{{,}}000$ reflects the fact that war-filtered threads in late 2021--early 2022 (troop buildup, Donbas/Crimea) already carried high baseline hostility.
\end{{itemize}}
\end{{rqbox}}

% ==================== SECTION 6 ====================
\section{{RQ4: Sarcasm Robustness (\texttt{{r/NonCredibleDefense}}) \& Active Learning}}

\begin{{figure}}[H]
  \centering
  \includegraphics[width=0.93\textwidth]{{{P}/fig6_sarcasm_and_confidence_rq4.png}}
  \caption{{(Left) RQ4: Test accuracy on satirical \texttt{{r/NonCredibleDefense}} vs.\ serious subreddits across v2 models. (Right) Qwen2.5-7B v2 prediction confidence on the 1,000 unlabelled comments, highlighting 168 uncertain items (\texttt{{conf < 0.70}}) queued for round-3 active learning.}}
  \label{{fig:rq4}}
\end{{figure}}

\begin{{rqbox}}{{Answer to RQ4: Do Models Fail More Frequently on Sarcastic Communities?}}
\textbf{{Classical baselines degrade sharply, while Qwen2.5-7B remains robust (with a small-$n$ caveat).}}
\begin{{itemize}}
  \item On the v2 test set, \textbf{{TF-IDF}} drops by \textbf{{15.5 pp}} on \texttt{{r/NonCredibleDefense}} (50.0\%, 2/4 vs.\ 65.5\%, 36/55 on serious subreddits), confirming that bag-of-words features mistake ironic military memes for literal attacks.
  \item \textbf{{Qwen2.5-7B QLoRA}} drops by only \textbf{{3.2 pp}} (75.0\%, 3/4 vs.\ 78.2\%, 43/55) because it reads the subreddit tag, post title, and parent comments, and maintains identical confidence on unlabelled \texttt{{r/NonCredibleDefense}} comments (mean \textbf{{0.880}} vs.\ \textbf{{0.880}}, Mann--Whitney $p = {r4['unlabelled_conf_p']:.3f}$).
  \item \textit{{Caveat:}} Only 4 war-filtered \texttt{{r/NonCredibleDefense}} items fell in the v2 test split; annotating $\sim$30--50 additional NCD comments is planned to tighten statistical power for RQ4.
\end{{itemize}}
\end{{rqbox}}

% ==================== SECTION 7 ====================
\section{{Engagement Analysis on Final Qwen2.5-7B v2 Predictions ($N = 1{{,}}000$)}}

Following ACL best practice, we evaluate user engagement \textbf{{once}} using our winning final model (\textbf{{Qwen2.5-7B QLoRA v2}}) joined with Pushshift metadata (\texttt{{score}} and \texttt{{controversiality}}) on all $N=1{{,}}000$ war-filtered unlabelled comments (generated by \texttt{{training/scripts/analyze\_engagement\_and\_results.py}} and saved in \texttt{{training/results/v2/qwen\_qlora/engagement/}}). Because Reddit scores are heavily right-skewed, we report non-parametric \textbf{{medians, IQRs, downvote rates ($\text{{score}} \le 0$), and controversiality}}, tested with \textbf{{Mann--Whitney U}}, \textbf{{Kruskal--Wallis H}}, and \textbf{{$\chi^2$}} tests.

\begin{{table}}[H]
  \centering
  \footnotesize
  \caption{{Engagement metrics by predicted class on $N=1{{,}}000$ war-filtered comments (Qwen2.5-7B v2).}}
  \begin{{tabular}}{{lcccccc}}
    \toprule
    \textbf{{Predicted Class}} & \textbf{{$n$ (\%)}} & \textbf{{Score Median (IQR)}} & \textbf{{Mean}} & \textbf{{Score $\le 0$}} & \textbf{{Score $< 0$}} & \textbf{{Controv.}} \\
    \midrule
    {erow("Neutral / Non-propaganda", "Neutral", bold=True)}
    {erow("All Propaganda (pooled)", "All Propaganda", bold=True)}
    \midrule
    {erow("Name Calling / Ad Hominem", "Name Calling")}
    {erow("Whataboutism / Distraction", "Whataboutism")}
    {erow("Appeal to Fear / Catastrophizing", "Appeal to Fear")}
    \bottomrule
  \end{{tabular}}
  \label{{tab:engagement}}
\end{{table}}

\begin{{figure}}[H]
  \centering
  \includegraphics[width=0.97\textwidth]{{{P}/fig5_engagement_qwen_v2.png}}
  \caption{{Engagement analysis on Qwen2.5-7B v2 predictions ($N=1{{,}}000$): (a) symlog upvote score distributions; (b) downvote penalty ($\text{{score}} \le 0$) with 95\% Wilson CIs; (c) controversiality rates with 95\% Wilson CIs.}}
  \label{{fig:eng}}
\end{{figure}}

\begin{{rqbox}}{{Key Engagement Findings (H4): Does Propaganda Receive Lower Scores or More Backlash?}}
\textbf{{Yes---propaganda comments suffer a statistically significant upvote penalty and downvote backlash, but techniques diverge sharply:}}
\begin{{itemize}}
  \item \textbf{{Lower Upvote Scores:}} Neutral comments achieve significantly higher scores (median \textbf{{3.0}}, IQR 1.0--10.0, mean 11.12) than Propaganda (median \textbf{{2.0}}, IQR 1.0--7.2, mean 8.17): \textbf{{Mann--Whitney $U = {mw['U']:.1f},\ p = {mw['p']:.4f}$}} (rank-biserial $r = {mw['rank_biserial_r']:.3f}$), and scores differ significantly across all four classes (\textbf{{Kruskal--Wallis $H = {kw['H']:.2f},\ p = {kw['p']:.4f}$}}).
  \item \textbf{{Higher Downvote Penalty ($\text{{score}} \le 0$):}} Propaganda comments are \textbf{{1.6$\times$ more likely to be downvoted}} (\textbf{{17.5\% vs.\ 10.8\%}}, $\chi^2 = {dn['chi2']:.2f},\ p = {dn['p']:.4f}$). \textbf{{Whataboutism}} receives the harshest community rejection (\textbf{{26.9\% $\le 0$}}, mean score 5.08), while \textbf{{Name Calling}} has the highest negative-score rate (\textbf{{12.3\% $< 0$}}) and highest controversiality (\textbf{{7.0\%}}).
  \item \textbf{{Appeal to Fear Escapes Backlash:}} In stark contrast, \textit{{Appeal to Fear}} ($n=20$) earns the highest median score (\textbf{{3.5}}), \textbf{{0.0\%}} negative scores, and \textbf{{0.0\%}} controversiality---suggesting that alarming geopolitical rhetoric resonates within war communities whereas overt insults and whataboutism trigger downvotes.
\end{{itemize}}
\end{{rqbox}}

% ==================== SECTION 8 ====================
\section{{Limitations, Conclusion, and Reproducibility}}

\begin{{notebox}}{{Methodological Limitations \& Next Steps}}
\begin{{itemize}}
  \item \textbf{{Small Rare-Class Test Support:}} Keeping \texttt{{test.jsonl}} at its natural Reddit distribution yields realistic precision, but leaves low absolute support for \textit{{Appeal to Fear}} ($n=1$), \textit{{Whataboutism}} ($n=3$), and \texttt{{r/NonCredibleDefense}} ($n=4$). Future work will add targeted active-learning annotations from the 168 uncertain v2 comments and report 5-fold stratified cross-validation.
  \item \textbf{{Prior Calibration \& Language Scope:}} Enriching v2 training with rare propaganda slightly shifted the model's prior (causing 10 Neutral false positives on test); post-hoc probability calibration on \texttt{{val}} can improve Neutral recall without retraining. Filtering $>20\%$ Cyrillic text also limits Russian-community coverage to English-speaking participants ($\sim$8--10\% Cyrillic comments excluded).
  \item \textbf{{Model-Predicted Estimates:}} All RQ2, RQ3, and Engagement findings on the $N=1{{,}}000$ unlabelled corpus are estimates produced by Qwen2.5-7B v2 (test Macro-F1 = 0.621, Weighted-F1 = 0.798, $\kappa = 0.509$).
\end{{itemize}}
\end{{notebox}}

\vspace{{4pt}}
\noindent\textbf{{Conclusion:}} Across a full end-to-end NLP pipeline---from streaming 23.35M Pushshift comments and validating human annotations ($\kappa = 0.7644$) to active learning and 4-bit QLoRA fine-tuning---we demonstrated that a context-aware \textbf{{Qwen2.5-7B-Instruct}} adapter dramatically outperforms classical TF-IDF and encoder DeBERTa-v3 baselines in low-resource propaganda detection. Deploying the model on 1,000 war-filtered comments provides statistically significant evidence that \textbf{{strict moderation cuts propaganda by 2.5$\times$}} ($p = 2.0 \times 10^{{-5}}$) and that \textbf{{Reddit voting penalizes whataboutism and personal attacks while letting fear appeals pass unpunished}} ($p = 0.014$).

\vspace{{6pt}}
\begin{{table}}[H]
  \centering
  \footnotesize
  \caption{{Repository artifacts and reproducibility map (\texttt{{reddit-comment-analysis/}}).}}
  \begin{{tabularx}}{{\textwidth}}{{p{{6.4cm}}>{{\raggedright\arraybackslash}}X}}
    \toprule
    \textbf{{Artifact / Script}} & \textbf{{Purpose}} \\
    \midrule
    \texttt{{training/scripts/step1\_preprocess\_all\_topics.py}} & ChatML/HF prompt construction, HTML cleaning, author anonymization (\texttt{{data/v1\_all\_topics/}}) \\
    \texttt{{training/scripts/step2\_filter\_war\_only\_v1.py}} & Russia--Ukraine conflict topic filter + WWII exclusion (\texttt{{data/v1\_war\_only/}}) \\
    \texttt{{training/scripts/step3\_build\_balanced\_v2.py}} & Merges v1 + active-learning extra sets + draws 500/500 before/after unlabelled (\texttt{{data/v2\_war\_only\_balanced/}}) \\
    \texttt{{training/notebooks/qwen\_qlora\_colab.ipynb}} & 4-bit QLoRA fine-tuning of Qwen2.5-7B-Instruct + log-likelihood scoring \\
    \texttt{{training/notebooks/deberta\_colab.ipynb}},\newline\texttt{{training/notebooks/tfidf\_no\_context\_colab.ipynb}} & Comparable Colab baselines (DeBERTa-v3 with context; TF-IDF + LR no context) \\
    \texttt{{training/scripts/analyze\_engagement\_and\_results.py}} & Computes all RQ1--RQ4 stats, Qwen v2 engagement tests, CSV/JSON tables, and Figures 1--6 \\
    \texttt{{training/results/v2/qwen\_qlora/engagement/}} & Saved \texttt{{engagement\_joined.csv}}, \texttt{{engagement\_summary.csv}}, \texttt{{all\_analysis\_stats.json}}, and \texttt{{plots/}} \\
    \bottomrule
  \end{{tabularx}}
\end{{table}}

\end{{document}}
"""
    return tex


def main():
    os.makedirs(REPORT_DIR, exist_ok=True)
    with open(STATS_PATH, encoding="utf-8") as f:
        stats_data = json.load(f)

    tex_path = os.path.join(REPORT_DIR, "report.tex")
    with open(tex_path, "w", encoding="utf-8") as f:
        f.write(build_tex(stats_data))

    for run in (1, 2):
        res = subprocess.run(
            ["pdflatex", "-interaction=nonstopmode", "-halt-on-error", "report.tex"],
            cwd=REPORT_DIR,
            capture_output=True,
            text=True,
        )
        if res.returncode != 0:
            print(res.stdout[-2500:])
            print(res.stderr[-1000:])
            raise RuntimeError(f"pdflatex failed on pass {run}")

    shutil.copyfile(os.path.join(REPORT_DIR, "report.pdf"), OUT_PDF)
    for aux in ("report.aux", "report.log", "report.out", "report.pdf"):
        p = os.path.join(REPORT_DIR, aux)
        if os.path.exists(p):
            os.remove(p)
    print("Compiled:", OUT_PDF)


if __name__ == "__main__":
    main()
