"""Full RQ1–RQ4 evaluation, Qwen v2 Engagement Analysis (H4), and publication-ready plots.

Reads all 6 model runs in `training/*_results/` and joins `qwen_v2_results`'s 1,000
unlabelled predictions with `data/v2_war_only_balanced/unlabelled.jsonl` metadata
(`score`, `controversiality`, `period`, `subreddit`, `created`).

Outputs:
    training/qwen_v2_results/engagement/
        engagement_joined.csv         all 1,000 comments with predictions + Reddit engagement metadata
        engagement_summary.csv        per-class & pooled Propaganda vs. Neutral stats table
        all_analysis_stats.json       all RQ1–RQ4 metrics, statistical tests, and p-values
        plots/
            fig1_model_comparison_rq1.png
            fig2_qwen_v2_per_class_and_cm.png
            fig3_moderation_gradient_rq2.png
            fig4_before_after_invasion_rq3.png
            fig5_engagement_qwen_v2.png
            fig6_sarcasm_and_confidence_rq4.png

Run from `reddit-comment-analysis/`:
    python3 training/analyze_engagement_and_results.py
"""

import csv
import glob
import json
import math
import os
from collections import Counter, defaultdict

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import stats

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
TRAIN_DIR = os.path.dirname(SCRIPTS_DIR)
ROOT = os.path.dirname(TRAIN_DIR)
RESULTS_DIR = os.path.join(TRAIN_DIR, "results")
UNL_META_PATH = os.path.join(ROOT, "data", "v2_war_only_balanced", "unlabelled.jsonl")
OUT_DIR = os.path.join(RESULTS_DIR, "v2", "qwen_qlora", "engagement")
PLOT_DIR = os.path.join(OUT_DIR, "plots")

LABELS = [
    "Neutral / Non-propaganda",
    "Name Calling / Ad Hominem",
    "Whataboutism / Distraction",
    "Appeal to Fear / Catastrophizing",
]
SHORT = {
    "Neutral / Non-propaganda": "Neutral",
    "Name Calling / Ad Hominem": "Name Calling",
    "Whataboutism / Distraction": "Whataboutism",
    "Appeal to Fear / Catastrophizing": "Appeal to Fear",
}
COLORS = {
    "Neutral": "#2E8B57",
    "Name Calling": "#D64545",
    "Whataboutism": "#8854D0",
    "Appeal to Fear": "#EB8A2F",
    "All Propaganda": "#C0392B",
}

GROUPS = {
    "Strict Moderation": {"CredibleDefense", "geopolitics"},
    "Pro-Ukraine": {"ukraine", "UkrainianConflict"},
    "Russian / Mixed": {"russia", "AskARussian", "UkraineRussiaReport"},
    "Satire (NCD)": {"NonCredibleDefense"},
}
SUB2GRP = {s: g for g, ss in GROUPS.items() for s in ss}

# Clean academic styling
plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 10,
    "axes.titlesize": 11.5,
    "axes.titleweight": "bold",
    "axes.labelsize": 10,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "grid.alpha": 0.25,
    "grid.linestyle": "--",
    "figure.facecolor": "white",
    "savefig.facecolor": "white",
    "savefig.dpi": 300,
    "savefig.bbox": "tight",
})


def find_file(rel_folder, filename):
    path = os.path.join(RESULTS_DIR, rel_folder, filename)
    if os.path.exists(path):
        return path
    matches = sorted(glob.glob(os.path.join(RESULTS_DIR, rel_folder, "**", filename), recursive=True))
    if not matches:
        raise FileNotFoundError(f"Could not find {filename} under training/results/{rel_folder}")
    return matches[0]


def prf_metrics(y_true, y_pred, labels):
    per_class = {}
    for l in labels:
        tp = sum(1 for a, b in zip(y_true, y_pred) if a == l and b == l)
        fp = sum(1 for a, b in zip(y_true, y_pred) if a != l and b == l)
        fn = sum(1 for a, b in zip(y_true, y_pred) if a == l and b != l)
        p = tp / (tp + fp) if (tp + fp) else 0.0
        r = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = 2 * p * r / (p + r) if (p + r) else 0.0
        per_class[SHORT[l]] = {"precision": round(p, 4), "recall": round(r, 4), "f1": round(f1, 4), "support": tp + fn}

    # Binary propaganda vs neutral
    yb = [0 if x == "Neutral / Non-propaganda" else 1 for x in y_true]
    pb = [0 if x == "Neutral / Non-propaganda" else 1 for x in y_pred]
    btp = sum(1 for a, b in zip(yb, pb) if a == 1 and b == 1)
    bfp = sum(1 for a, b in zip(yb, pb) if a == 0 and b == 1)
    bfn = sum(1 for a, b in zip(yb, pb) if a == 1 and b == 0)
    bp = btp / (btp + bfp) if (btp + bfp) else 0.0
    br = btp / (btp + bfn) if (btp + bfn) else 0.0
    bf1 = 2 * bp * br / (bp + br) if (bp + br) else 0.0
    wf1 = sum(per_class[SHORT[l]]["f1"] * per_class[SHORT[l]]["support"] for l in labels) / len(y_true)
    return per_class, round(wf1, 4), {"precision": round(bp, 4), "recall": round(br, 4), "f1": round(bf1, 4)}


def wilson_ci(k, n, z=1.96):
    if n == 0:
        return 0.0, 0.0
    p = k / n
    denom = 1 + z**2 / n
    center = (p + z**2 / (2 * n)) / denom
    half = (z * math.sqrt((p * (1 - p) + z**2 / (4 * n)) / n)) / denom
    return max(0.0, center - half), min(1.0, center + half)


def load_all_runs():
    specs = [
        ("TF-IDF v1",  os.path.join("v1", "tfidf"),      "v1", "TF-IDF + LR\n(No Context)"),
        ("DeBERTa v1", os.path.join("v1", "deberta"),    "v1", "DeBERTa-v3\n(With Context)"),
        ("Qwen2.5 v1", os.path.join("v1", "qwen_qlora"), "v1", "Qwen2.5-7B QLoRA\n(With Context)"),
        ("TF-IDF v2",  os.path.join("v2", "tfidf"),      "v2", "TF-IDF + LR\n(No Context)"),
        ("DeBERTa v2", os.path.join("v2", "deberta"),    "v2", "DeBERTa-v3\n(With Context)"),
        ("Qwen2.5 v2", os.path.join("v2", "qwen_qlora"), "v2", "Qwen2.5-7B QLoRA\n(With Context)"),
    ]
    out = {}
    for key, folder, ver, disp in specs:
        tp = json.load(open(find_file(folder, "test_preds.json"), encoding="utf-8"))
        vp = json.load(open(find_file(folder, "val_preds.json"), encoding="utf-8"))
        y = [r["gold"] for r in tp["preds"]]
        p = [r["pred"] for r in tp["preds"]]
        per_class, wf1, bin_prop = prf_metrics(y, p, LABELS)
        out[key] = {
            "version": ver,
            "display": disp,
            "test_metrics": {**tp["metrics"], "weighted_f1": wf1, "binary_propaganda": bin_prop},
            "val_metrics": vp["metrics"],
            "per_class": per_class,
            "test_preds": tp["preds"],
        }
    return out


def build_engagement_dataframe():
    meta_map = {}
    with open(UNL_META_PATH, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            ex = json.loads(line)
            m = ex["meta"]
            text = ex["messages"][1]["content"].split("Comment to classify:\n", 1)[-1].strip()
            meta_map[m["comment_id"]] = {**m, "text_snippet": text[:200]}

    preds_path = find_file(os.path.join("v2", "qwen_qlora"), "unlabelled_preds.jsonl")
    rows = []
    with open(preds_path, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            p = json.loads(line)
            cid = p["comment_id"]
            if cid not in meta_map:
                continue
            m = meta_map[cid]
            rows.append({
                "comment_id": cid,
                "subreddit": p["subreddit"],
                "community_group": SUB2GRP.get(p["subreddit"], "Other"),
                "period": m["period"],
                "created": m["created"],
                "score": int(m["score"]),
                "controversiality": int(m["controversiality"]),
                "pred": p["pred"],
                "pred_short": SHORT[p["pred"]],
                "is_propaganda": 0 if p["pred"] == "Neutral / Non-propaganda" else 1,
                "confidence": float(p["confidence"]),
                "margin": float(p["margin"]),
                "entropy": float(p["entropy"]),
                "text_snippet": m["text_snippet"],
            })
    return pd.DataFrame(rows)


def compute_engagement_stats(df):
    summary_rows = []
    groups = [
        ("Neutral", df[df["is_propaganda"] == 0]),
        ("All Propaganda", df[df["is_propaganda"] == 1]),
    ] + [(SHORT[l], df[df["pred"] == l]) for l in LABELS[1:]]

    for name, sub in groups:
        sc = sub["score"].to_numpy(dtype=float)
        ct = sub["controversiality"].to_numpy(dtype=int)
        q25, med, q75 = np.percentile(sc, [25, 50, 75])
        n = len(sub)
        summary_rows.append({
            "class": name,
            "n": n,
            "pct_of_total": round(100.0 * n / len(df), 2),
            "score_median": round(float(med), 2),
            "score_q25": round(float(q25), 2),
            "score_q75": round(float(q75), 2),
            "score_mean": round(float(sc.mean()), 2),
            "score_std": round(float(sc.std(ddof=1)), 2) if n > 1 else 0.0,
            "pct_score_le_0": round(100.0 * float((sc <= 0).mean()), 2),
            "pct_score_lt_0": round(100.0 * float((sc < 0).mean()), 2),
            "pct_score_ge_10": round(100.0 * float((sc >= 10).mean()), 2),
            "n_controversial": int(ct.sum()),
            "pct_controversial": round(100.0 * float(ct.mean()), 2),
        })

    sc_neu = df.loc[df["is_propaganda"] == 0, "score"].to_numpy()
    sc_pro = df.loc[df["is_propaganda"] == 1, "score"].to_numpy()
    u_stat, p_u = stats.mannwhitneyu(sc_pro, sc_neu, alternative="two-sided")
    rank_biserial = 1.0 - (2.0 * u_stat) / (len(sc_pro) * len(sc_neu))

    kw_stat, p_kw = stats.kruskal(*[df.loc[df["pred"] == l, "score"].to_numpy() for l in LABELS])

    ct_controv = [
        [int((df.loc[df["is_propaganda"] == 1, "controversiality"] == 1).sum()),
         int((df.loc[df["is_propaganda"] == 1, "controversiality"] == 0).sum())],
        [int((df.loc[df["is_propaganda"] == 0, "controversiality"] == 1).sum()),
         int((df.loc[df["is_propaganda"] == 0, "controversiality"] == 0).sum())],
    ]
    chi2_controv, p_controv, _, _ = stats.chi2_contingency(ct_controv)

    ct_down = [
        [int((sc_pro <= 0).sum()), int((sc_pro > 0).sum())],
        [int((sc_neu <= 0).sum()), int((sc_neu > 0).sum())],
    ]
    chi2_down, p_down, _, _ = stats.chi2_contingency(ct_down)

    tests = {
        "mann_whitney_score_prop_vs_neu": {
            "U": round(float(u_stat), 2), "p": float(p_u), "rank_biserial_r": round(float(rank_biserial), 4)
        },
        "kruskal_wallis_score_4class": {"H": round(float(kw_stat), 4), "p": float(p_kw)},
        "chi2_downvoted_le0_prop_vs_neu": {"chi2": round(float(chi2_down), 4), "p": float(p_down)},
        "chi2_controversial_prop_vs_neu": {"chi2": round(float(chi2_controv), 4), "p": float(p_controv)},
    }
    return pd.DataFrame(summary_rows), tests


def compute_rq_stats(runs, df):
    # RQ2: Strict Moderation vs Partisan
    strict = df[df["community_group"] == "Strict Moderation"]
    partisan = df[df["community_group"].isin(["Pro-Ukraine", "Russian / Mixed"])]
    ct_mod = [
        [int(strict["is_propaganda"].sum()), int((strict["is_propaganda"] == 0).sum())],
        [int(partisan["is_propaganda"].sum()), int((partisan["is_propaganda"] == 0).sum())],
    ]
    chi2_mod, p_mod, _, _ = stats.chi2_contingency(ct_mod)

    rq2_by_sub = {}
    for sub, g in df.groupby("subreddit"):
        rq2_by_sub[sub] = {
            "group": SUB2GRP[sub],
            "n": int(len(g)),
            "n_prop": int(g["is_propaganda"].sum()),
            "pct_prop": round(100.0 * float(g["is_propaganda"].mean()), 2),
            "counts": {SHORT[l]: int((g["pred"] == l).sum()) for l in LABELS},
        }

    # RQ3: Before vs After 2022-02-24
    bef = df[df["period"] == "before"]
    aft = df[df["period"] == "after"]
    ct_ba_bin = [
        [int((bef["is_propaganda"] == 0).sum()), int(bef["is_propaganda"].sum())],
        [int((aft["is_propaganda"] == 0).sum()), int(aft["is_propaganda"].sum())],
    ]
    chi2_ba_bin, p_ba_bin, _, _ = stats.chi2_contingency(ct_ba_bin)
    ct_ba_4 = [
        [int((bef["pred"] == l).sum()) for l in LABELS],
        [int((aft["pred"] == l).sum()) for l in LABELS],
    ]
    chi2_ba_4, p_ba_4, _, _ = stats.chi2_contingency(ct_ba_4)

    # RQ4: Sarcasm (r/NonCredibleDefense vs others) on v2 test
    rq4 = {}
    for key in ["TF-IDF v2", "DeBERTa v2", "Qwen2.5 v2"]:
        preds = runs[key]["test_preds"]
        ncd = [r for r in preds if r["subreddit"] == "NonCredibleDefense"]
        oth = [r for r in preds if r["subreddit"] != "NonCredibleDefense"]
        rq4[key] = {
            "ncd_correct": sum(r["gold"] == r["pred"] for r in ncd),
            "ncd_total": len(ncd),
            "ncd_acc": round(sum(r["gold"] == r["pred"] for r in ncd) / len(ncd), 4) if ncd else 0.0,
            "other_correct": sum(r["gold"] == r["pred"] for r in oth),
            "other_total": len(oth),
            "other_acc": round(sum(r["gold"] == r["pred"] for r in oth) / len(oth), 4) if oth else 0.0,
        }

    ncd_conf = df.loc[df["subreddit"] == "NonCredibleDefense", "confidence"].to_numpy()
    ser_conf = df.loc[df["subreddit"] != "NonCredibleDefense", "confidence"].to_numpy()
    _, p_conf = stats.mannwhitneyu(ncd_conf, ser_conf)

    return {
        "rq2": {
            "strict_pct": round(100.0 * float(strict["is_propaganda"].mean()), 2),
            "strict_n": int(len(strict)),
            "partisan_pct": round(100.0 * float(partisan["is_propaganda"].mean()), 2),
            "partisan_n": int(len(partisan)),
            "chi2": round(float(chi2_mod), 4),
            "p": float(p_mod),
            "by_subreddit": rq2_by_sub,
        },
        "rq3": {
            "before_n": int(len(bef)),
            "before_prop_pct": round(100.0 * float(bef["is_propaganda"].mean()), 2),
            "before_counts": {SHORT[l]: int((bef["pred"] == l).sum()) for l in LABELS},
            "after_n": int(len(aft)),
            "after_prop_pct": round(100.0 * float(aft["is_propaganda"].mean()), 2),
            "after_counts": {SHORT[l]: int((aft["pred"] == l).sum()) for l in LABELS},
            "chi2_binary": round(float(chi2_ba_bin), 4),
            "p_binary": float(p_ba_bin),
            "chi2_4class": round(float(chi2_ba_4), 4),
            "p_4class": float(p_ba_4),
        },
        "rq4": {
            "v2_test_accuracy": rq4,
            "unlabelled_ncd_mean_conf": round(float(ncd_conf.mean()), 4),
            "unlabelled_other_mean_conf": round(float(ser_conf.mean()), 4),
            "unlabelled_conf_p": float(p_conf),
        },
    }


# ============================================================ PLOTS

def plot_fig1_model_comparison(runs):
    fig, axes = plt.subplots(1, 2, figsize=(11.5, 4.4), sharey=True)
    panels = [
        ("v1", "v1 Test Set (n = 28, train = 86)", ["TF-IDF v1", "DeBERTa v1", "Qwen2.5 v1"]),
        ("v2", "v2 Test Set (n = 59, train = 172)", ["TF-IDF v2", "DeBERTa v2", "Qwen2.5 v2"]),
    ]
    metric_specs = [
        ("accuracy", "Accuracy", "#4A6FA5"),
        ("macro_f1", "Macro-F1", "#E07A5F"),
        ("kappa",    "Cohen's κ", "#2E8B57"),
    ]
    x = np.arange(3)
    w = 0.25

    for ax, (_, title, keys) in zip(axes, panels):
        for i, (mkey, mlabel, color) in enumerate(metric_specs):
            vals = [runs[k]["test_metrics"][mkey] for k in keys]
            bars = ax.bar(x + (i - 1) * w, vals, width=w, label=mlabel, color=color, edgecolor="white", linewidth=0.8)
            for b, v in zip(bars, vals):
                ax.text(b.get_x() + b.get_width() / 2, v + 0.018, f"{v:.2f}",
                        ha="center", va="bottom", fontsize=8.5, fontweight="bold")
        ax.set_xticks(x)
        ax.set_xticklabels([runs[k]["display"] for k in keys], fontsize=9.5)
        ax.set_title(title, pad=10)
        ax.set_ylim(0, 1.08)
        ax.set_axisbelow(True)

    axes[0].set_ylabel("Score")
    axes[1].legend(frameon=True, facecolor="white", edgecolor="#dddddd", loc="upper left")
    fig.suptitle("RQ1: Model Comparison Across Iterations (v1 vs. v2 Held-Out Test Sets)", fontsize=13, fontweight="bold", y=1.02)
    plt.tight_layout()
    plt.savefig(os.path.join(PLOT_DIR, "fig1_model_comparison_rq1.png"))
    plt.close()


def plot_fig2_qwen_v2_cm_and_f1(runs):
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.0, 4.6), gridspec_kw={"width_ratios": [1.1, 1.0]})

    # Left: Qwen v2 confusion matrix (n=59)
    preds = runs["Qwen2.5 v2"]["test_preds"]
    short_order = [SHORT[l] for l in LABELS]
    idx = {l: i for i, l in enumerate(LABELS)}
    cm = np.zeros((4, 4), dtype=int)
    for r in preds:
        cm[idx[r["gold"]], idx[r["pred"]]] += 1
    cm_norm = cm / np.maximum(cm.sum(axis=1, keepdims=True), 1)

    im = ax1.imshow(cm_norm, cmap="Blues", vmin=0, vmax=1.0)
    ax1.set_xticks(range(4))
    ax1.set_yticks(range(4))
    ax1.set_xticklabels(short_order, rotation=20, ha="right", fontsize=9)
    ax1.set_yticklabels(short_order, fontsize=9)
    ax1.set_xlabel("Predicted Label")
    ax1.set_ylabel("Gold (Human) Label")
    ax1.set_title("Qwen2.5-7B v2 Confusion Matrix (Test, n = 59)", pad=10)
    ax1.grid(False)
    for i in range(4):
        for j in range(4):
            val = cm[i, j]
            pct = 100.0 * cm_norm[i, j]
            txt_color = "white" if cm_norm[i, j] > 0.55 else "#1a1a1a"
            ax1.text(j, i, f"{val}\n({pct:.0f}%)", ha="center", va="center",
                     color=txt_color, fontsize=9, fontweight="bold" if i == j else "normal")

    # Right: Per-class F1 on v2 Test (TF-IDF v2 vs DeBERTa v2 vs Qwen2.5 v2) + Qwen v1 marker
    classes = short_order
    x = np.arange(len(classes))
    w = 0.25
    models = [
        ("TF-IDF v2",  "TF-IDF v2 (no ctx)", "#7F8C8D"),
        ("DeBERTa v2", "DeBERTa-v3 v2",      "#4A6FA5"),
        ("Qwen2.5 v2", "Qwen2.5-7B QLoRA v2", "#2E8B57"),
    ]
    for i, (mkey, mlabel, col) in enumerate(models):
        vals = [runs[mkey]["per_class"][c]["f1"] for c in classes]
        bars = ax2.bar(x + (i - 1) * w, vals, width=w, label=mlabel, color=col, edgecolor="white")
        for b, v in zip(bars, vals):
            if v > 0:
                ax2.text(b.get_x() + b.get_width() / 2, v + 0.018, f"{v:.2f}",
                         ha="center", va="bottom", fontsize=8, fontweight="bold")
            else:
                ax2.text(b.get_x() + b.get_width() / 2, 0.015, "0.00",
                         ha="center", va="bottom", fontsize=7.5, color="#888888")

    # Annotate Whataboutism jump from v1 (0.00) -> v2 (0.57)
    ax2.annotate("v1 Qwen: 0.00\n→ v2: 0.57!", xy=(2 + w, 0.57), xytext=(1.55, 0.77),
                 arrowprops=dict(arrowstyle="->", color="#D64545", lw=1.4),
                 fontsize=8.5, fontweight="bold", color="#D64545",
                 bbox=dict(boxstyle="round,pad=0.25", fc="#FFF5F5", ec="#D64545", lw=0.8))

    ax2.set_xticks(x)
    ax2.set_xticklabels([f"{c}\n(n={runs['Qwen2.5 v2']['per_class'][c]['support']})" for c in classes], fontsize=9)
    ax2.set_ylabel("F1-Score")
    ax2.set_ylim(0, 1.05)
    ax2.set_title("Per-Class F1 on Final v2 Test Set (n = 59)", pad=10)
    ax2.legend(frameon=True, facecolor="white", edgecolor="#dddddd", fontsize=8.5, loc="upper right")
    ax2.set_axisbelow(True)

    plt.tight_layout()
    plt.savefig(os.path.join(PLOT_DIR, "fig2_qwen_v2_per_class_and_cm.png"))
    plt.close()


def plot_fig3_moderation_gradient(df, rq2):
    subs = sorted(df["subreddit"].unique(), key=lambda s: df.loc[df["subreddit"] == s, "is_propaganda"].mean())
    fig, ax = plt.subplots(figsize=(10.5, 5.2))

    y = np.arange(len(subs))
    techs = ["Name Calling", "Whataboutism", "Appeal to Fear"]
    left = np.zeros(len(subs))

    for t in techs:
        vals = np.array([100.0 * (df.loc[df["subreddit"] == s, "pred_short"] == t).mean() for s in subs])
        ax.barh(y, vals, left=left, height=0.62, label=t, color=COLORS[t], edgecolor="white", linewidth=0.7)
        left += vals

    # Annotate total propaganda % and community role
    group_tags = {
        "Strict Moderation": "[Strict Control]",
        "Satire (NCD)": "[Satire]",
        "Pro-Ukraine": "[Pro-UA]",
        "Russian / Mixed": "[RU / Mixed]",
    }
    for i, s in enumerate(subs):
        n_s = int((df["subreddit"] == s).sum())
        tot = left[i]
        tag = group_tags[SUB2GRP[s]]
        ax.text(tot + 0.5, i, f"{tot:.1f}%  {tag} (n={n_s})", va="center", ha="left", fontsize=9, fontweight="bold")

    ax.set_yticks(y)
    ax.set_yticklabels([f"r/{s}" for s in subs], fontsize=10)
    ax.set_xlabel("Predicted Propaganda Rate (%)")
    ax.set_xlim(0, 35)
    ax.set_title(
        f"RQ2: Moderation Gradient Across 8 Subreddits (Qwen2.5-7B v2, N = {len(df):,})\n"
        f"Strict Controls ({rq2['strict_pct']:.1f}%) vs. Partisan Forums ({rq2['partisan_pct']:.1f}%): "
        f"χ² = {rq2['chi2']:.2f}, p = {rq2['p']:.1e}",
        pad=12,
    )
    ax.legend(title="Propaganda Technique", frameon=True, facecolor="white", edgecolor="#dddddd", loc="lower right")
    ax.set_axisbelow(True)
    plt.tight_layout()
    plt.savefig(os.path.join(PLOT_DIR, "fig3_moderation_gradient_rq2.png"))
    plt.close()


def plot_fig4_before_after_invasion(df, rq3):
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.0, 4.6), gridspec_kw={"width_ratios": [1.0, 1.15]})

    # Left: Propaganda techniques Before vs After (n=500 each)
    cats = ["All Propaganda", "Name Calling", "Whataboutism", "Appeal to Fear"]
    bef_pct, aft_pct = [], []
    bef = df[df["period"] == "before"]
    aft = df[df["period"] == "after"]
    for c in cats:
        if c == "All Propaganda":
            bef_pct.append(100.0 * bef["is_propaganda"].mean())
            aft_pct.append(100.0 * aft["is_propaganda"].mean())
        else:
            bef_pct.append(100.0 * (bef["pred_short"] == c).mean())
            aft_pct.append(100.0 * (aft["pred_short"] == c).mean())

    x = np.arange(len(cats))
    w = 0.34
    b1 = ax1.bar(x - w / 2, bef_pct, width=w, label="Before Feb 24, 2022 (n=500)", color="#5B84B1", edgecolor="white")
    b2 = ax1.bar(x + w / 2, aft_pct, width=w, label="After Feb 24, 2022 (n=500)",  color="#D64545", edgecolor="white")
    for bars in (b1, b2):
        for b in bars:
            v = b.get_height()
            ax1.text(b.get_x() + b.get_width() / 2, v + 0.35, f"{v:.1f}%", ha="center", va="bottom", fontsize=8.5, fontweight="bold")
    ax1.set_xticks(x)
    ax1.set_xticklabels(cats, fontsize=9.5)
    ax1.set_ylabel("Share of Comments (%)")
    ax1.set_ylim(0, 22)
    ax1.set_title(f"Overall Shift (χ² = {rq3['chi2_binary']:.2f}, p = {rq3['p_binary']:.3f})", pad=10)
    ax1.legend(frameon=True, facecolor="white", edgecolor="#dddddd", fontsize=8.5, loc="upper right")
    ax1.set_axisbelow(True)

    # Right: Per-subreddit Before -> After (7 subreddits present in both periods)
    subs7 = sorted([s for s in df["subreddit"].unique() if s != "UkraineRussiaReport"],
                   key=lambda s: df.loc[(df["subreddit"] == s) & (df["period"] == "after"), "is_propaganda"].mean())
    y = np.arange(len(subs7))
    b_vals = [100.0 * df.loc[(df["subreddit"] == s) & (df["period"] == "before"), "is_propaganda"].mean() for s in subs7]
    a_vals = [100.0 * df.loc[(df["subreddit"] == s) & (df["period"] == "after"),  "is_propaganda"].mean() for s in subs7]

    for i, (bv, av) in enumerate(zip(b_vals, a_vals)):
        col = "#D64545" if av >= bv else "#2E8B57"
        ax2.plot([bv, av], [i, i], color=col, linewidth=2.2, alpha=0.85, zorder=2)
    ax2.scatter(b_vals, y, color="#5B84B1", s=70, zorder=3, label="Before Feb 24, 2022")
    ax2.scatter(a_vals, y, color="#D64545", s=70, zorder=3, label="After Feb 24, 2022")
    for i, (bv, av) in enumerate(zip(b_vals, a_vals)):
        delta = av - bv
        sign = "+" if delta >= 0 else ""
        ax2.text(max(bv, av) + 0.8, i, f"{sign}{delta:.1f} pp", va="center", ha="left",
                 fontsize=8.5, fontweight="bold", color="#D64545" if delta > 0 else "#2E8B57")

    ax2.set_yticks(y)
    ax2.set_yticklabels([f"r/{s}" for s in subs7], fontsize=9.5)
    ax2.set_xlabel("Predicted Propaganda Rate (%)")
    ax2.set_xlim(0, 34)
    ax2.set_title("Per-Subreddit Change (5 of 7 Subreddits Increased)", pad=10)
    ax2.legend(frameon=True, facecolor="white", edgecolor="#dddddd", fontsize=8.5, loc="lower right")
    ax2.set_axisbelow(True)

    fig.suptitle("RQ3: Before vs. After the February 24, 2022 Full-Scale Invasion (Qwen2.5-7B v2, N = 1,000)",
                 fontsize=12.5, fontweight="bold", y=1.02)
    plt.tight_layout()
    plt.savefig(os.path.join(PLOT_DIR, "fig4_before_after_invasion_rq3.png"))
    plt.close()


def plot_fig5_engagement(df, eng_tests):
    fig, axes = plt.subplots(1, 3, figsize=(13.5, 4.6), gridspec_kw={"width_ratios": [1.35, 1.0, 1.0]})

    order = ["Neutral", "Name Calling", "Whataboutism", "Appeal to Fear"]
    palette = [COLORS[c] for c in order]

    # Panel A: Score distribution (symlog scale boxplot + median labels)
    ax = axes[0]
    data = [df.loc[df["pred_short"] == c, "score"].to_numpy() for c in order]
    bp = ax.boxplot(
        data, patch_artist=True, widths=0.52, showfliers=True,
        flierprops=dict(marker="o", markersize=3, alpha=0.25, markeredgecolor="none", markerfacecolor="#555555"),
        medianprops=dict(color="#111111", linewidth=2.0),
        whiskerprops=dict(color="#444444", linewidth=1.1),
        capprops=dict(color="#444444", linewidth=1.1),
    )
    for patch, col in zip(bp["boxes"], palette):
        patch.set_facecolor(col)
        patch.set_alpha(0.78)
        patch.set_edgecolor("#333333")

    ax.set_yscale("symlog", linthresh=5)
    ax.axhline(0, color="#888888", linestyle=":", linewidth=1.0)
    for i, arr in enumerate(data, start=1):
        med = np.median(arr)
        ax.text(i, med + (0.6 if med >= 0 else -0.8), f"med={med:.1f}",
                ha="center", va="bottom", fontsize=8.2, fontweight="bold",
                bbox=dict(boxstyle="round,pad=0.15", fc="white", ec="none", alpha=0.85))
    ax.set_xticks(range(1, 5))
    ax.set_xticklabels([f"{c}\n(n={len(d)})" for c, d in zip(order, data)], fontsize=8.8)
    ax.set_ylabel("Comment Score / Upvotes (symlog)")
    mw = eng_tests["mann_whitney_score_prop_vs_neu"]
    kw = eng_tests["kruskal_wallis_score_4class"]
    ax.set_title(f"(a) Upvote Score Distribution\nMW Prop vs Neu p={mw['p']:.3f} | KW p={kw['p']:.3f}", pad=8)

    # Panel B: Downvoted rate (score <= 0) with 95% Wilson CI
    ax = axes[1]
    rates, lo_err, hi_err = [], [], []
    for c in order:
        sub = df[df["pred_short"] == c]
        k = int((sub["score"] <= 0).sum())
        n = len(sub)
        p_hat = k / n
        lo, hi = wilson_ci(k, n)
        rates.append(100 * p_hat)
        lo_err.append(100 * (p_hat - lo))
        hi_err.append(100 * (hi - p_hat))
    x = np.arange(len(order))
    bars = ax.bar(x, rates, yerr=[lo_err, hi_err], capsize=4, color=palette, alpha=0.85, edgecolor="white", width=0.58)
    for b, r, hi in zip(bars, rates, hi_err):
        ax.text(b.get_x() + b.get_width() / 2, r + hi + 1.0, f"{r:.1f}%", ha="center", va="bottom", fontsize=8.5, fontweight="bold")
    ax.set_xticks(x)
    ax.set_xticklabels(order, rotation=18, ha="right", fontsize=8.8)
    ax.set_ylabel("Comments with Score ≤ 0 (%)")
    ax.set_ylim(0, max(r + h for r, h in zip(rates, hi_err)) + 8)
    dp = eng_tests["chi2_downvoted_le0_prop_vs_neu"]["p"]
    ax.set_title(f"(b) Downvote Penalty (Score ≤ 0)\nProp 17.5% vs Neu 10.8% (p={dp:.3f})", pad=8)
    ax.set_axisbelow(True)

    # Panel C: Controversiality rate (controversiality = 1) with 95% Wilson CI
    ax = axes[2]
    crates, clo, chi = [], [], []
    for c in order:
        sub = df[df["pred_short"] == c]
        k = int((sub["controversiality"] == 1).sum())
        n = len(sub)
        p_hat = k / n
        lo, hi = wilson_ci(k, n)
        crates.append(100 * p_hat)
        clo.append(100 * (p_hat - lo))
        chi.append(100 * (hi - p_hat))
    bars = ax.bar(x, crates, yerr=[clo, chi], capsize=4, color=palette, alpha=0.85, edgecolor="white", width=0.58)
    for b, r, hi in zip(bars, crates, chi):
        ax.text(b.get_x() + b.get_width() / 2, r + hi + 0.5, f"{r:.1f}%", ha="center", va="bottom", fontsize=8.5, fontweight="bold")
    ax.set_xticks(x)
    ax.set_xticklabels(order, rotation=18, ha="right", fontsize=8.8)
    ax.set_ylabel("Controversial Comments (%)")
    ax.set_ylim(0, max(r + h for r, h in zip(crates, chi)) + 4.5)
    cp = eng_tests["chi2_controversial_prop_vs_neu"]["p"]
    ax.set_title(f"(c) Controversiality Rate\n(Prop 5.6% vs Neu 5.8%, p={cp:.2f})", pad=8)
    ax.set_axisbelow(True)

    fig.suptitle("Engagement Analysis on Final Qwen2.5-7B v2 Predictions (N = 1,000 War-Filtered Comments)",
                 fontsize=12.5, fontweight="bold", y=1.02)
    plt.tight_layout()
    plt.savefig(os.path.join(PLOT_DIR, "fig5_engagement_qwen_v2.png"))
    plt.close()


def plot_fig6_sarcasm_and_confidence(runs, df, rq4):
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(11.5, 4.3))

    # Left: RQ4 Sarcasm robustness (r/NonCredibleDefense vs Serious Subreddits, v2 test)
    models = ["TF-IDF v2", "DeBERTa v2", "Qwen2.5 v2"]
    labels_x = ["TF-IDF v2\n(No Context)", "DeBERTa-v3 v2\n(Collapsed)", "Qwen2.5-7B v2\n(QLoRA)"]
    ncd_acc = [100 * rq4["v2_test_accuracy"][m]["ncd_acc"] for m in models]
    oth_acc = [100 * rq4["v2_test_accuracy"][m]["other_acc"] for m in models]

    x = np.arange(len(models))
    w = 0.34
    b1 = ax1.bar(x - w / 2, oth_acc, width=w, label="Serious Subreddits (n=55)", color="#4A6FA5", edgecolor="white")
    b2 = ax1.bar(x + w / 2, ncd_acc, width=w, label="r/NonCredibleDefense (n=4)", color="#EB8A2F", edgecolor="white")
    for bars in (b1, b2):
        for b in bars:
            v = b.get_height()
            ax1.text(b.get_x() + b.get_width() / 2, v + 1.5, f"{v:.1f}%", ha="center", va="bottom", fontsize=8.8, fontweight="bold")
    ax1.set_xticks(x)
    ax1.set_xticklabels(labels_x, fontsize=9)
    ax1.set_ylabel("Test Accuracy (%)")
    ax1.set_ylim(0, 100)
    ax1.set_title("RQ4: Sarcasm Robustness (v2 Test Set)", pad=10)
    ax1.legend(frameon=True, facecolor="white", edgecolor="#dddddd", fontsize=8.5, loc="upper left")
    ax1.set_axisbelow(True)

    # Right: Confidence distribution of Qwen v2 on 1,000 unlabelled comments (Active Learning)
    conf_neu = df.loc[df["is_propaganda"] == 0, "confidence"].to_numpy()
    conf_pro = df.loc[df["is_propaganda"] == 1, "confidence"].to_numpy()
    bins = np.linspace(0.3, 1.0, 22)
    ax2.hist(conf_neu, bins=bins, alpha=0.65, color=COLORS["Neutral"], label=f"Neutral (n={len(conf_neu)})", edgecolor="white")
    ax2.hist(conf_pro, bins=bins, alpha=0.75, color=COLORS["Name Calling"], label=f"Propaganda (n={len(conf_pro)})", edgecolor="white")
    ax2.axvspan(0.30, 0.70, color="#F9E79F", alpha=0.35, label="Uncertain zone (to_check.csv)")
    ax2.axvline(0.70, color="#B7950B", linestyle="--", linewidth=1.3)
    n_unc = int((df["confidence"] < 0.70).sum())
    ax2.text(0.50, ax2.get_ylim()[1] * 0.72, f"{n_unc} uncertain\ncomments\n(conf < 0.70)",
             ha="center", va="center", fontsize=8.5, fontweight="bold", color="#7D6608")
    ax2.set_xlabel("Model Prediction Confidence (max class probability)")
    ax2.set_ylabel("Number of Comments")
    ax2.set_title(f"Qwen2.5-7B v2 Confidence on Unlabelled Data (mean = {df['confidence'].mean():.3f})", pad=10)
    ax2.legend(frameon=True, facecolor="white", edgecolor="#dddddd", fontsize=8.2, loc="upper left")
    ax2.set_axisbelow(True)

    plt.tight_layout()
    plt.savefig(os.path.join(PLOT_DIR, "fig6_sarcasm_and_confidence_rq4.png"))
    plt.close()


def main():
    os.makedirs(PLOT_DIR, exist_ok=True)
    runs = load_all_runs()
    df = build_engagement_dataframe()
    eng_df, eng_tests = compute_engagement_stats(df)
    rq_stats = compute_rq_stats(runs, df)

    # Save tabular outputs inside training/qwen_v2_results/engagement/
    df.to_csv(os.path.join(OUT_DIR, "engagement_joined.csv"), index=False)
    eng_df.to_csv(os.path.join(OUT_DIR, "engagement_summary.csv"), index=False)

    summary_json = {
        "rq1_models": {
            k: {
                "version": v["version"],
                "test_metrics": v["test_metrics"],
                "val_metrics": v["val_metrics"],
                "per_class": v["per_class"],
            }
            for k, v in runs.items()
        },
        "rq2_moderation": rq_stats["rq2"],
        "rq3_before_after": rq_stats["rq3"],
        "rq4_sarcasm": rq_stats["rq4"],
        "engagement_summary": eng_df.to_dict(orient="records"),
        "engagement_tests": eng_tests,
    }
    with open(os.path.join(OUT_DIR, "all_analysis_stats.json"), "w", encoding="utf-8") as f:
        json.dump(summary_json, f, indent=2, ensure_ascii=False)

    # Generate all 6 plots
    plot_fig1_model_comparison(runs)
    plot_fig2_qwen_v2_cm_and_f1(runs)
    plot_fig3_moderation_gradient(df, rq_stats["rq2"])
    plot_fig4_before_after_invasion(df, rq_stats["rq3"])
    plot_fig5_engagement(df, eng_tests)
    plot_fig6_sarcasm_and_confidence(runs, df, rq_stats["rq4"])

    print("Engagement summary:")
    print(eng_df.to_string(index=False))
    print("\nSaved outputs to:", os.path.relpath(OUT_DIR, ROOT))
    print("Plots:", sorted(os.listdir(PLOT_DIR)))


if __name__ == "__main__":
    main()
