"""Build the v2 Russia–Ukraine war LoRA dataset (`data/lora_v2/`).

What it does:
1. Runs `annotations/train_extra.jsonl` and `annotations/test_extra.jsonl` through
   `filter_ru_ua.is_ru_ua_war()` and `prepare_lora_data.make_example()` (same prompt
   format, cleaning, context, and username anonymization as v1).
2. Concatenates:
   - `train`: `data/lora_ru_ua/train.jsonl` + filtered `train_extra.jsonl`, then
     balances `train.jsonl` so all 4 labels have approximately the same count
     (stratified downsampling of Neutral; the full unbalanced train is also saved
     as `train_full.jsonl`).
   - `val`:   `data/lora_ru_ua/val.jsonl` (unchanged so val stays comparable to v1).
   - `test`:  `data/lora_ru_ua/test.jsonl` + filtered `test_extra.jsonl` (kept at
     its natural distribution — never balanced).
3. Draws a balanced `unlabelled.jsonl` of strictly Russia–Ukraine war comments with
   the EXACT same number of comments BEFORE `2022-02-24` and AFTER `2022-02-24`.
4. Exports clean Hugging Face formats (`hf/messages`, `hf/prompt_completion`,
   `hf/text`, `hf/alpaca`, `hf/meta`) and `stats.json`.

Run from `reddit-comment-analysis/`:
    .venv/bin/python training/build_v2_data.py
    .venv/bin/python training/build_v2_data.py --unlabelled-per-period 1000
"""

import argparse
import hashlib
import json
import os
import random
import sqlite3
import sys
from collections import Counter, defaultdict

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(SCRIPTS_DIR))
sys.path.insert(0, ROOT)
sys.path.insert(0, SCRIPTS_DIR)

from backend.config import ANNOT_DIR, LABELS_FILE, SAMPLE_FILE                # noqa: E402
from backend.indexer import db_path, parse_date                               # noqa: E402
from backend.sampling import BOT_RE, DELETED, is_mostly_latin, words_no_quotes  # noqa: E402
import step1_preprocess_all_topics as prep                                 # noqa: E402
import step2_filter_war_only_v1 as flt                                     # noqa: E402


def load_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def process_extra(path, sys_msg, args, label_names, seen_ids, strict=False):
    """Filter an extra annotation file through filter_ru_ua and format via prepare_lora_data."""
    kept, dropped = [], []
    for r in load_jsonl(path):
        cid = r["comment_id"]
        if cid in seen_ids:
            continue
        ok, filter_why = flt.is_ru_ua_war(
            r["subreddit"], r.get("post_title"), r.get("post_text"), r.get("text"),
            context=r.get("context"), strict=strict,
        )
        if not ok:
            dropped.append({
                "source": os.path.basename(path),
                "comment_id": cid, "subreddit": r["subreddit"],
                "label": r.get("label"), "filter_reason": filter_why,
                "post_title": prep.clean(r.get("post_title")),
                "text": prep.clean(r.get("text")),
            })
            continue
        label = r.get("label")
        if label not in label_names:
            continue
        item = {**r, "group": os.path.basename(path).replace(".jsonl", "")}
        ex = prep.make_example(item, sys_msg, args, label)
        ex["meta"]["annotators"] = [r.get("annotator", "unknown")]
        ex["meta"]["agreement"] = "single"
        ex["meta"]["filter_reason"] = filter_why
        kept.append(ex)
        seen_ids.add(cid)
    return kept, dropped


def balance_train(rows, neutral_cap, seed):
    """Downsample Neutral / Non-propaganda (stratified by subreddit) so all 4 labels
    have approximately the same number of examples without duplicating any comment."""
    rng = random.Random(seed)
    neutral, non_neutral = [], []
    for r in rows:
        if r["label"].lower().startswith("neutral"):
            neutral.append(r)
        else:
            non_neutral.append(r)

    if neutral_cap is None:
        counts = Counter(r["label"] for r in non_neutral)
        neutral_cap = round(sum(counts.values()) / max(1, len(counts)))

    if len(neutral) <= neutral_cap:
        out = list(rows)
        rng.shuffle(out)
        return out

    # Stratified pick across subreddits so every community stays represented
    by_sub = defaultdict(list)
    for r in neutral:
        by_sub[r["meta"]["subreddit"]].append(r)
    for sub in by_sub:
        by_sub[sub].sort(key=lambda r: r["meta"]["comment_id"])
        rng.shuffle(by_sub[sub])

    picked = []
    subs = sorted(by_sub)
    while len(picked) < neutral_cap and any(by_sub.values()):
        for sub in subs:
            if by_sub[sub] and len(picked) < neutral_cap:
                picked.append(by_sub[sub].pop())

    out = non_neutral + picked
    rng.shuffle(out)
    return out


def draw_war_period(subs, target_total, period_label, start, end, seed, exclude, min_words=25, max_words=300):
    """Draw up to `target_total` strictly Russia–Ukraine war comments inside [start, end),
    spread evenly across subreddits (with automatic top-up if a subreddit has fewer)."""
    if target_total <= 0:
        return []

    # Per-subreddit quota with small buffer so we can hit exact target_total even if a sub runs dry
    # (e.g., r/UkraineRussiaReport has 0 comments before 2022-02-24).
    per_sub_cap = max(1, (target_total * 2) // len(subs))
    buckets = {}

    for sub in subs:
        path = db_path(sub)
        if not os.path.exists(path):
            buckets[sub] = []
            continue
        con = sqlite3.connect(path)
        con.create_function(
            "rnk", 1,
            lambda cid: int(hashlib.sha1(f"{seed}:{period_label}:{cid}".encode()).hexdigest()[:12], 16),
            deterministic=True,
        )
        sql = (
            "SELECT c.id, c.link, c.parent, c.author, c.body, c.score, c.controv, c.created, p.title, p.selftext "
            "FROM comments c LEFT JOIN posts p ON p.id = c.link "
            "WHERE c.created >= ? AND c.created < ? AND c.body NOT IN ('[deleted]', '[removed]', '') "
            "AND length(c.body) BETWEEN ? AND ? ORDER BY rnk(c.id)"
        )
        got = []
        print(f"  [{period_label}] r/{sub}: scanning (cap {per_sub_cap}) …", flush=True)
        for row in con.execute(sql, (start, end, min_words * 2, max_words * 30)):
            cid, link, parent, author, body, score, controv, created, title, selftext = row
            if cid in exclude or not author or BOT_RE.search(author) or author == "[deleted]":
                continue
            ok, reason = flt.is_ru_ua_war(sub, title, selftext, body, strict=True)
            if not ok:
                continue
            if not (min_words <= words_no_quotes(body) <= max_words) or not is_mostly_latin(body):
                continue
            got.append({
                "comment_id": cid, "subreddit": sub, "link_id": link, "parent_id": parent,
                "post_title": title or "", "author": author, "text": body,
                "post_text": selftext if (selftext or "").strip() not in DELETED else None,
                "context": prep.thread_context(con, link, parent), "score": score,
                "controversiality": controv, "created": created,
                "period": period_label, "group": "unlabelled", "filter_reason": reason,
            })
            exclude.add(cid)
            if len(got) >= per_sub_cap:
                break
        con.close()
        buckets[sub] = got
        print(f"  [{period_label}] r/{sub}: found {len(got)}", flush=True)

    # Round-robin across subreddits until we reach exact target_total
    out = []
    idx = {sub: 0 for sub in subs}
    while len(out) < target_total:
        progressed = False
        for sub in subs:
            if idx[sub] < len(buckets[sub]) and len(out) < target_total:
                out.append(buckets[sub][idx[sub]])
                idx[sub] += 1
                progressed = True
        if not progressed:
            break
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--v1-dir", default=os.path.join(ROOT, "data", "v1_war_only"))
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "v2_war_only_balanced"))
    ap.add_argument("--max-context", type=int, default=4)
    ap.add_argument("--context-chars", type=int, default=600)
    ap.add_argument("--post-chars", type=int, default=800)
    ap.add_argument("--neutral-cap", type=int, default=30,
                    help="max Neutral comments in balanced train.jsonl (default: 30, close to the other 3 labels)")
    ap.add_argument("--unlabelled-per-period", type=int, default=500,
                    help="war-only unlabelled comments BEFORE 2022-02-24 and the SAME number AFTER (default: 500 + 500 = 1000)")
    ap.add_argument("--unlabelled-seed", default="lora-v2-balanced")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()

    with open(LABELS_FILE, encoding="utf-8") as f:
        labels = json.load(f)["labels"]
    label_names = {l["name"] for l in labels}
    with open(SAMPLE_FILE, encoding="utf-8") as f:
        sample = json.load(f)
    sys_msg = prep.system_prompt(labels)

    # 1. Load existing v1 (lora_ru_ua) splits
    v1_train = load_jsonl(os.path.join(args.v1_dir, "train.jsonl"))
    v1_val   = load_jsonl(os.path.join(args.v1_dir, "val.jsonl"))
    v1_test  = load_jsonl(os.path.join(args.v1_dir, "test.jsonl"))
    seen_ids = {r["meta"]["comment_id"] for r in v1_train + v1_val + v1_test}

    # 2. Filter & format train_extra.jsonl and test_extra.jsonl
    extra_train, dropped_train = process_extra(
        os.path.join(ANNOT_DIR, "train_extra.jsonl"), sys_msg, args, label_names, seen_ids, strict=False
    )
    extra_test, dropped_test = process_extra(
        os.path.join(ANNOT_DIR, "test_extra.jsonl"), sys_msg, args, label_names, seen_ids, strict=False
    )

    # 3. Concatenate + balance train
    train_full = v1_train + extra_train
    train_balanced = balance_train(train_full, args.neutral_cap, args.seed)
    val_v2 = list(v1_val)
    test_v2 = v1_test + extra_test

    rng = random.Random(args.seed)
    rng.shuffle(test_v2)

    os.makedirs(args.out, exist_ok=True)
    split = {"train": train_balanced, "val": val_v2, "test": test_v2}
    for name, rows in split.items():
        prep.write_jsonl(os.path.join(args.out, f"{name}.jsonl"), rows)
    prep.write_jsonl(os.path.join(args.out, "train_unbalanced_v1_plus_extra.jsonl"), train_full)
    prep.write_jsonl(os.path.join(args.out, "dropped_offtopic_extra.jsonl"), dropped_train + dropped_test)

    # 4. Draw balanced before / after 2022-02-24 strictly war-only unlabelled comments
    unl = []
    if args.unlabelled_per_period > 0:
        fl = sample["settings"]["filters"]
        start = parse_date(fl["period_start"])
        event = parse_date(fl["event_date"])      # 2022-02-24
        end   = parse_date(fl["period_end"])
        subs  = sample["settings"]["subreddits"]
        exclude = set(seen_ids) | {it["comment_id"] for it in sample["items"]}

        print(f"Drawing {args.unlabelled_per_period} BEFORE + {args.unlabelled_per_period} AFTER {fl['event_date']} …")
        before_raw = draw_war_period(subs, args.unlabelled_per_period, "before", start, event, args.unlabelled_seed, exclude)
        after_raw  = draw_war_period(subs, args.unlabelled_per_period, "after",  event, end,   args.unlabelled_seed, exclude)

        # Guarantee exact 50/50 size even if one period had fewer available comments
        n_eq = min(len(before_raw), len(after_raw))
        before_raw, after_raw = before_raw[:n_eq], after_raw[:n_eq]

        combined_raw = before_raw + after_raw
        rng.shuffle(combined_raw)
        unl = [prep.make_example(it, sys_msg, args) for it in combined_raw]
        prep.write_jsonl(os.path.join(args.out, "unlabelled.jsonl"), unl)

    prep.export_hf(os.path.join(args.out, "hf"), split, unl)

    stats = {
        "v1_counts": {"train": len(v1_train), "val": len(v1_val), "test": len(v1_test)},
        "extra_kept": {"train_extra": len(extra_train), "test_extra": len(extra_test)},
        "extra_dropped": {"train_extra": len(dropped_train), "test_extra": len(dropped_test)},
        "train_full": {"n": len(train_full), "labels": dict(Counter(r["label"] for r in train_full))},
        "splits": {k: {"n": len(v), "labels": dict(Counter(r["label"] for r in v))} for k, v in split.items()},
        "unlabelled": {
            "total": len(unl),
            "by_period": dict(Counter(r["meta"]["period"] for r in unl)),
            "by_subreddit_before": dict(sorted(Counter(r["meta"]["subreddit"] for r in unl if r["meta"]["period"] == "before").items())),
            "by_subreddit_after": dict(sorted(Counter(r["meta"]["subreddit"] for r in unl if r["meta"]["period"] == "after").items())),
        },
    }
    with open(os.path.join(args.out, "stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=1, ensure_ascii=False)
    print(json.dumps(stats, indent=1, ensure_ascii=False))
    print(f"→ {os.path.relpath(args.out, ROOT)}/")


if __name__ == "__main__":
    main()
