"""Turn the human annotations into a chat-format dataset for LoRA fine-tuning (and build
prompts in the exact same format for comments that still need a label).

Every example shows the model what the annotator saw in the app:
    subreddit  →  post title (+ post text)  →  previous comments in the thread  →  the comment to label
and the answer is the label name.

Run from the project folder (reddit-comment-analysis/):

    python training/prepare_lora_data.py                       # train / val / test from the annotations
    python training/prepare_lora_data.py --unlabelled 50       # + 50 new unlabelled comments per subreddit
                                                               #   (needs the SQLite indexes in cache/)

Output (data/lora/):
    train.jsonl, val.jsonl, test.jsonl   {"messages": [system, user, assistant], "label": ..., "meta": {...}}
    disagreements.jsonl                  comments where the annotators disagree (left out by default)
    unlabelled.jsonl                     {"messages": [system, user], "meta": {...}}  → for the model to label
    stats.json                           counts per split / label, settings used
    hf/                                  the same data in clean Hugging Face formats (see export_hf):
                                         messages/, prompt_completion/, text/ (Qwen template), alpaca/, meta/

Rules kept from docs/PROJECT_CONTEXT.md:
    - the test split is the exam: never train or tune on it, evaluate on it once at the end;
    - pilot items only go to train (they calibrated the rules, they are not part of the gold set).
"""

import argparse
import hashlib
import html
import json
import os
import random
import sqlite3
import sys
from collections import Counter, defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)

from backend.config import ANNOTATORS_DIR, LABELS_FILE, SAMPLE_FILE  # noqa: E402
from backend.indexer import db_path, parse_date                       # noqa: E402
from backend.sampling import BOT_RE, DELETED, is_mostly_latin, words_no_quotes  # noqa: E402


# ============================================================ text helpers

def clean(text):
    """HTML entities (sometimes double-escaped), Reddit's non-breaking spaces, trailing spaces."""
    text = html.unescape(html.unescape(text or ""))
    text = text.replace("\u00a0", " ").replace("&#x200B;", "").replace("\u200b", "")
    lines = [l.rstrip() for l in text.split("\n")]
    out, blank = [], 0                      # collapse runs of empty lines
    for l in lines:
        blank = blank + 1 if not l.strip() else 0
        if blank <= 1:
            out.append(l)
    return "\n".join(out).strip()


def clip(text, n):
    text = clean(text)
    return text if len(text) <= n else text[:n].rstrip() + " […]"


# ============================================================ prompt format

def system_prompt(labels):
    lines = ["You label Reddit comments about the Russia–Ukraine war by propaganda technique.",
             "You get the subreddit, the post title, the previous comments in the thread (context only) "
             "and the comment to classify. Label ONLY the comment to classify; lines starting with '>' "
             "are quotes of someone else.",
             "",
             "Labels:"]
    for l in labels:
        lines.append(f"- {l['name']}: {l['description']}")
    lines += ["", "If several techniques occur, pick the dominant one.",
              "Answer with the label name only, exactly as written above."]
    return "\n".join(lines)


def user_prompt(item, max_ctx, ctx_chars, post_chars):
    # usernames → "User A", "User B", … (same person = same letter inside one example), so the model
    # learns from the text and not from who wrote it
    names = {}

    def who(author):
        if not author or author == "[deleted]":
            return "[deleted user]"
        if author not in names:
            names[author] = "User " + (chr(65 + len(names)) if len(names) < 26 else str(len(names) + 1))
        return names[author]

    parts = [f"Subreddit: r/{item['subreddit']}",
             f"Post title: {clean(item.get('post_title')) or '(unknown)'}"]
    if item.get("post_text"):
        parts.append(f"Post text: {clip(item['post_text'], post_chars)}")

    chain = [c for c in (item.get("context") or []) if c.get("text")]
    hidden = max(0, len(chain) - max_ctx) if max_ctx >= 0 else 0
    chain = chain[hidden:]
    if chain:
        parts.append("")
        parts.append("Previous comments (top-level first, the last one is the direct parent):")
        if hidden:
            parts.append(f"[… {hidden} earlier comment{'s' if hidden > 1 else ''} omitted]")
        labelled = [(who(c.get("author")), c) for c in chain]
        target = who(item.get("author"))
        for i, (name, c) in enumerate(labelled, 1):
            parts.append(f"[{i}] {name}: {clip(c['text'], ctx_chars)}")
    else:
        target = who(item.get("author"))
        parts.append("")
        parts.append("Previous comments: none (this is a top-level reply to the post).")
    parts += ["", "Comment to classify:", f"{target}: {clean(item['text'])}"]
    return "\n".join(parts)


def make_example(item, sys_msg, args, label=None):
    msgs = [{"role": "system", "content": sys_msg},
            {"role": "user", "content": user_prompt(item, args.max_context, args.context_chars, args.post_chars)}]
    if label is not None:
        msgs.append({"role": "assistant", "content": label})
    meta = {k: item.get(k) for k in ("comment_id", "subreddit", "link_id", "period", "group",
                                     "score", "controversiality", "created")}
    meta["n_context"] = len(item.get("context") or [])
    return {"messages": msgs, **({"label": label} if label is not None else {}), "meta": meta}


# ============================================================ loading

def load_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def load_annotations():
    by_comment = defaultdict(dict)             # comment_id → {annotator: record}
    for fn in sorted(os.listdir(ANNOTATORS_DIR)):
        if fn.endswith(".jsonl"):
            for r in load_jsonl(os.path.join(ANNOTATORS_DIR, fn)):
                by_comment[r["comment_id"]][r["annotator"]] = r
    return by_comment


def thread_context(con, link, parent, max_depth=20):
    """Ancestors of a comment via the (indexed) post id, top-level first."""
    rows = con.execute("SELECT id, parent, author, body FROM comments WHERE link = ?", (link,)).fetchall()
    by_id = {r[0]: r for r in rows}
    chain = []
    while parent and parent.startswith("t1_") and len(chain) < max_depth:
        r = by_id.get(parent[3:])
        if not r:
            break
        chain.append({"id": r[0], "author": r[2], "text": r[3]})
        parent = r[1]
    return chain[::-1]


def item_from_index(sub, comment_id):
    """Rebuild a sample-like item from the subreddit's SQLite index (for comments labelled outside the sample)."""
    path = db_path(sub)
    if not os.path.exists(path):
        return None
    con = sqlite3.connect(path)
    try:
        row = con.execute("SELECT c.link, c.parent, c.author, c.body, c.score, c.controv, c.created, "
                          "p.title, p.selftext FROM comments c LEFT JOIN posts p ON p.id = c.link "
                          "WHERE c.id = ?", (comment_id,)).fetchone()
        if not row:
            return None
        link, parent, author, body, score, controv, created, title, selftext = row
        return {"comment_id": comment_id, "subreddit": sub, "link_id": link, "parent_id": parent,
                "post_title": title or "", "author": author, "text": body,
                "post_text": selftext if (selftext or "").strip() not in DELETED else None,
                "context": thread_context(con, link, parent), "score": score,
                "controversiality": controv, "created": created}
    finally:
        con.close()


# ============================================================ gold labels

def resolve(records, policy):
    """One label per comment from 1+ annotators. Returns (label or None, reason)."""
    recs = [r for r in records.values() if not r.get("unsure")]
    if not recs:
        return None, "unsure"
    labels = Counter(r["label"] for r in recs)
    if len(labels) == 1:
        return recs[0]["label"], "agree" if len(recs) > 1 else "single"
    top, n = labels.most_common(1)[0]
    if n > len(recs) / 2:                       # 3+ annotators with a majority
        return top, "majority"
    if policy == "neutral-loses":               # disagreement Neutral vs. technique → keep the technique
        tech = [l for l in labels if not l.lower().startswith("neutral")]
        if len(tech) == 1:
            return tech[0], "technique-wins"
    return None, "disagree"


def stratified_split(rows, val_frac, test_frac, seed):
    """Per label: shuffle (seeded), then cut test / val / train. Pilot items always go to train."""
    rng = random.Random(seed)
    split = {"train": [], "val": [], "test": []}
    by_label = defaultdict(list)
    for r in rows:
        (split["train"] if r["meta"].get("group") == "pilot" else by_label[r["label"]]).append(r)
    for label in sorted(by_label):
        group = sorted(by_label[label], key=lambda r: r["meta"]["comment_id"])
        rng.shuffle(group)
        n_test = round(len(group) * test_frac)
        n_val = round(len(group) * val_frac)
        if len(group) >= 3:                     # keep at least one example of each label in every split
            n_test, n_val = max(1, n_test), max(1, n_val)
        split["test"] += group[:n_test]
        split["val"] += group[n_test:n_test + n_val]
        split["train"] += group[n_test + n_val:]
    for k in split:
        rng.shuffle(split[k])
    return split


# ============================================================ new comments to label

def draw_unlabelled(subs, n, seed, start, end, exclude, min_words=25, max_words=300):
    """n new comments per subreddit, same filters as the annotation sample, seeded order."""
    out = []
    for sub in subs:
        path = db_path(sub)
        if not os.path.exists(path):
            print(f"  r/{sub}: not indexed, skipped")
            continue
        con = sqlite3.connect(path)
        con.create_function("rnk", 1, lambda cid: int(hashlib.sha1(f"{seed}:{cid}".encode()).hexdigest()[:12], 16),
                            deterministic=True)
        sql = ("SELECT c.id, c.link, c.parent, c.author, c.body, c.score, c.controv, c.created, p.title, p.selftext "
               "FROM comments c LEFT JOIN posts p ON p.id = c.link "
               "WHERE c.created >= ? AND c.created < ? AND c.body NOT IN ('[deleted]', '[removed]', '') "
               "AND length(c.body) BETWEEN ? AND ? ORDER BY rnk(c.id)")
        got = 0
        print(f"  r/{sub}: drawing {n} …", flush=True)
        for row in con.execute(sql, (start, end, min_words * 2, max_words * 30)):
            cid, link, parent, author, body, score, controv, created, title, selftext = row
            if cid in exclude or not author or BOT_RE.search(author) or author == "[deleted]":
                continue
            if not (min_words <= words_no_quotes(body) <= max_words) or not is_mostly_latin(body):
                continue
            out.append({"comment_id": cid, "subreddit": sub, "link_id": link, "parent_id": parent,
                        "post_title": title or "", "author": author, "text": body,
                        "post_text": selftext if (selftext or "").strip() not in DELETED else None,
                        "context": thread_context(con, link, parent), "score": score,
                        "controversiality": controv, "created": created, "group": "unlabelled"})
            got += 1
            if got >= n:
                break
        con.close()
    return out


# ============================================================ main

def write_jsonl(path, rows):
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def qwen_text(messages):
    """Qwen2/2.5/3 ChatML, exactly what tokenizer.apply_chat_template produces."""
    return "".join(f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>\n" for m in messages)


def export_hf(out, split, unlabelled):
    """Clean files for Hugging Face (datasets / TRL SFTTrainer / Unsloth / Axolotl / LLaMA-Factory):
    only the training fields, every row with the same keys. The ids are in the same order in meta/.

        hf/messages/            {"messages": [system, user, assistant]}           TRL / Unsloth / Axolotl "chat_template"
        hf/prompt_completion/   {"prompt": [system, user], "completion": [assistant]}
                                → TRL computes the loss only on the answer (completion_only_loss)
        hf/text/                {"text": "<|im_start|>system…<|im_end|>…assistant\\nLABEL<|im_end|>\\n"}
                                → any trainer; Qwen chat template already applied
        hf/alpaca/              {"instruction": system, "input": user, "output": label}   LLaMA-Factory
        hf/meta/                {"comment_id", "subreddit", "label", ...} one line per example, same order
        hf/labels.json          the label names (for scoring / constrained decoding)
    For unlabelled.jsonl the answer is missing: messages/prompt end at the user turn and text ends with
    "<|im_start|>assistant\\n" (= add_generation_prompt=True), ready for model.generate / label scoring.
    """
    sets = dict(split)
    if unlabelled:
        sets["unlabelled"] = unlabelled
    for sub in ("messages", "prompt_completion", "text", "alpaca", "meta"):
        os.makedirs(os.path.join(out, sub), exist_ok=True)
    labels = set()
    for name, rows in sets.items():
        msg, pc, txt, alp, meta = [], [], [], [], []
        for r in rows:
            m = r["messages"]
            prompt = [x for x in m if x["role"] != "assistant"]
            label = r.get("label")
            if label is not None:
                labels.add(label)
                msg.append({"messages": prompt + [{"role": "assistant", "content": label}]})
                pc.append({"prompt": prompt, "completion": [{"role": "assistant", "content": label}]})
                txt.append({"text": qwen_text(prompt + [{"role": "assistant", "content": label}])})
            else:
                msg.append({"messages": prompt})
                pc.append({"prompt": prompt})
                txt.append({"text": qwen_text(prompt) + "<|im_start|>assistant\n"})
            alp.append({"instruction": prompt[0]["content"], "input": prompt[1]["content"], "output": label or ""})
            mt = r.get("meta", {})
            meta.append({"comment_id": str(mt.get("comment_id")), "subreddit": str(mt.get("subreddit")),
                         "label": label or "", "period": str(mt.get("period") or ""),
                         "group": str(mt.get("group") or ""), "n_context": int(mt.get("n_context") or 0)})
        for sub, data in (("messages", msg), ("prompt_completion", pc), ("text", txt), ("alpaca", alp), ("meta", meta)):
            write_jsonl(os.path.join(out, sub, f"{name}.jsonl"), data)
    with open(os.path.join(out, "labels.json"), "w", encoding="utf-8") as f:
        json.dump(sorted(labels), f, indent=1, ensure_ascii=False)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "v1_all_topics"))
    ap.add_argument("--max-context", type=int, default=4,
                    help="how many previous comments to include (closest to the comment; -1 = all, as stored)")
    ap.add_argument("--context-chars", type=int, default=600, help="clip each previous comment to N chars")
    ap.add_argument("--post-chars", type=int, default=800, help="clip the post text to N chars")
    ap.add_argument("--disagreements", choices=["drop", "neutral-loses"], default="drop",
                    help="what to do when two annotators disagree (default: leave the comment out)")
    ap.add_argument("--val", type=float, default=0.10)
    ap.add_argument("--test", type=float, default=0.25)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--unlabelled", type=int, default=0, help="also draw N new comments per subreddit to label")
    ap.add_argument("--unlabelled-seed", default="lora-1", help="change it to get a different batch")
    args = ap.parse_args()

    with open(LABELS_FILE, encoding="utf-8") as f:
        labels = json.load(f)["labels"]
    label_names = {l["name"] for l in labels}
    with open(SAMPLE_FILE, encoding="utf-8") as f:
        sample = json.load(f)
    items = {it["comment_id"]: it for it in sample["items"]}
    sys_msg = system_prompt(labels)

    annotations = load_annotations()
    examples, disagreements, reasons, missing = [], [], Counter(), []
    for cid, recs in sorted(annotations.items()):
        label, why = resolve(recs, args.disagreements)
        reasons[why] += 1
        first = next(iter(recs.values()))
        item = items.get(cid) or item_from_index(first["subreddit"], cid)
        if item is None:                         # not in the sample and not indexed: title only, no thread
            missing.append(cid)
            item = {"comment_id": cid, "subreddit": first["subreddit"], "link_id": first.get("link_id"),
                    "post_title": first.get("post_title"), "author": first.get("author"),
                    "text": first["text"], "context": []}
        item = {**item, "group": item.get("group", "outside-sample")}
        if label is None:
            if why == "disagree":
                ex = make_example(item, sys_msg, args)
                ex["meta"]["labels"] = {a: r["label"] for a, r in recs.items()}
                disagreements.append(ex)
            continue
        if label not in label_names:
            print(f"warning: {cid} has a label that is no longer in labels.json: {label!r} — skipped")
            continue
        ex = make_example(item, sys_msg, args, label)
        ex["meta"]["annotators"] = sorted(recs)
        ex["meta"]["agreement"] = why
        examples.append(ex)

    split = stratified_split(examples, args.val, args.test, args.seed)

    os.makedirs(args.out, exist_ok=True)
    for name, rows in split.items():
        write_jsonl(os.path.join(args.out, f"{name}.jsonl"), rows)
    write_jsonl(os.path.join(args.out, "disagreements.jsonl"), disagreements)

    unl = []
    if args.unlabelled:
        st = sample["settings"]["filters"]
        start, end = parse_date(st["period_start"]), parse_date(st["period_end"])
        print("Drawing unlabelled comments (this scans the indexes, can take a few minutes)…")
        unl = draw_unlabelled(sample["settings"]["subreddits"], args.unlabelled, args.unlabelled_seed,
                              start, end, exclude=set(annotations) | set(items))
        unl = [make_example(it, sys_msg, args) for it in unl]
        write_jsonl(os.path.join(args.out, "unlabelled.jsonl"), unl)

    if not unl and os.path.exists(os.path.join(args.out, "unlabelled.jsonl")):   # keep the last drawn batch
        with open(os.path.join(args.out, "unlabelled.jsonl"), encoding="utf-8") as f:
            unl_for_hf = [json.loads(l) for l in f if l.strip()]
    else:
        unl_for_hf = unl
    export_hf(os.path.join(args.out, "hf"), split, unl_for_hf)

    def chars(rows):
        n = sorted(sum(len(m["content"]) for m in r["messages"]) for r in rows)
        return {"median": n[len(n) // 2], "max": n[-1]} if n else {}

    stats = {
        "settings": vars(args) | {"out": os.path.relpath(args.out, ROOT)},
        "annotated_comments": len(annotations),
        "resolution": dict(reasons),
        "context_from_title_only": missing,
        "splits": {k: {"n": len(v), "labels": dict(Counter(r["label"] for r in v))} for k, v in split.items()},
        "disagreements": len(disagreements),
        "unlabelled": len(unl),
        "prompt_chars": chars(examples),
    }
    with open(os.path.join(args.out, "stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=1, ensure_ascii=False)
    print(json.dumps({k: stats[k] for k in ("resolution", "splits", "disagreements", "unlabelled", "prompt_chars")},
                     indent=1, ensure_ascii=False))
    if missing:
        print(f"note: {len(missing)} comment(s) had no thread context (not in sample.json and not found in the local index): title only")
    print(f"→ {os.path.relpath(args.out, ROOT)}/")


if __name__ == "__main__":
    main()
