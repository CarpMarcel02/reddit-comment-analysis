"""Filter the labelled dataset to Russia–Ukraine war comments only, and draw new
unlabelled comments that are strictly about the Russia–Ukraine war.

Does NOT touch your original annotations/ or data/lora/ files. Everything is written
to data/lora_ru_ua/ (in the same chat + Hugging Face formats as prepare_lora_data.py).

Run from the project folder (reddit-comment-analysis/):

    .venv/bin/python training/filter_ru_ua.py                  # filter labelled + draw 50/sub unlabelled
    .venv/bin/python training/filter_ru_ua.py --unlabelled 200 # draw 200/sub (= 1,600) war-only unlabelled
    .venv/bin/python training/filter_ru_ua.py --unlabelled 0   # filter labelled only

Outputs (data/lora_ru_ua/):
    train.jsonl, val.jsonl, test.jsonl   war-only labelled splits
    disagreements.jsonl                  war-only disagreements
    dropped_labeled.jsonl                labelled comments excluded as off-topic (inspect to double-check!)
    unlabelled.jsonl                     new unlabelled comments strictly from Russia–Ukraine war threads
    hf/                                  clean Hugging Face formats (messages, prompt_completion, text, alpaca, meta)
    stats.json                           counts kept vs. dropped per subreddit and per label
"""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from collections import Counter

SCRIPTS_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(SCRIPTS_DIR))
sys.path.insert(0, ROOT)
sys.path.insert(0, SCRIPTS_DIR)

from backend.config import LABELS_FILE, SAMPLE_FILE                           # noqa: E402
from backend.indexer import db_path, parse_date                               # noqa: E402
from backend.sampling import BOT_RE, DELETED, is_mostly_latin, words_no_quotes  # noqa: E402
import step1_preprocess_all_topics as prep                                 # noqa: E402


# ============================================================ Russia–Ukraine war filter

# Subreddits dedicated exclusively to the Russia–Ukraine war
WAR_SUBREDDITS = {"UkrainianConflict", "UkraineRussiaReport"}

# Terms that unambiguously refer to the Russia–Ukraine conflict in 2021–2023
UNAMBIGUOUS_RE = re.compile(
    r"\b("
    r"zelensk\w*|donbas\w*|donetsk|luhansk|lugansk|crimea\w*|"
    r"bakhmut|mariupol|kherson|kharkiv|kharkov|melitopol|zaporizh\w*|"
    r"avdiivka|soledar|bucha|irpin|hostomel|severodonetsk|lysychansk|"
    r"izium|izyum|kupiansk|balakleya|balakliia|chornobaivka|kramatorsk|sloviansk|"
    r"azov(?:stal)?|maidan|banderist\w*|banderite\w*|prigozhin|shoigu|gerasimov|"
    r"kadyrov\w*|wagner\b|himars|bayraktar|nord\s*stream|kerch|"
    r"special\s+military\s+operation|denazif\w*|demilitariz\w*|"
    r"russo[- ]ukrain\w*|russia[- ]ukrain\w*|ukrain\w*[- ]russia\w*|"
    r"war\s+in\s+ukraine|ukraine\s+war|invasion\s+of\s+ukraine|ukraine\s+(?:conflict\s+)?megathread|"
    r"russian\s+(?:invasion|offensive|forces|troops|army|military|soldiers|losses|combat|strike|strikes|shelling|occupation|aggression|propaganda|mobilization|conscripts?|officer)|"
    r"ukrainian\s+(?:conflict|resistance|forces|troops|army|military|soldiers|offensive|counteroffensive|refugees?|civilians?|frontline|positions?)|"
    r"lpr\b|dpr\b|ldnr\b|afu\b|zsu\b"
    r")\b",
    re.I,
)

UKRAINE_RE = re.compile(r"\b(ukrain\w*|ukranian\w*|kyiv|kiev|odesa|odessa|lviv|lvov|dnipro|mykolaiv|sumy|chernihiv|poltava)\b", re.I)
RUSSIA_RE = re.compile(r"\b(russi\w*|putin\w*|kremlin|moscow|medvedev|lavrov|fsb|gru|vdv|belarus\w*|lukashenko|nato)\b", re.I)
PUTIN_RE = re.compile(r"\b(putin\w*|kremlin)\b", re.I)
WAR_RE = re.compile(
    r"\b("
    r"war|wars|warfare|conflict|invad\w*|invasion|troops?|army|military|soldiers?|frontline|combat|"
    r"shelling|missiles?|airstrikes?|strikes?|drones?|artillery|tanks?|weapons?|ammunition|ammo|"
    r"ceasefire|occup\w*|annex\w*|separatist\w*|refugees?|mobiliz\w*|conscript\w*|"
    r"sanctions?|embargo|swift|nuclear|nukes?|pows?|prisoners?\s+of\s+war|casualties|"
    r"offensive|counteroffensive|retreat\w*|air\s+defense|javelins?|stingers?|patriots?|leopards?|abrams|f-16|atacms|mig-29"
    r")\b",
    re.I,
)

# Historical / clearly non-2022-war posts (e.g. WWII photos in r/russia or r/NonCredibleDefense)
HISTORICAL_RE = re.compile(
    r"\b(ww2|wwii|world\s+war\s+(?:i|ii|1|2)|stalingrad|19[1-9]\d|catherine\s+the\s+great|yeltsin|tsar|czar|soviet\s+photo)\b",
    re.I,
)

# Megathreads in AskARussian / CredibleDefense that are explicitly about the war
WAR_MEGATHREAD_RE = re.compile(r"\bwar\b.*\bmegathread\b|\bmegathread\b.*\bwar\b", re.I)


def is_ru_ua_war(subreddit, post_title, post_text="", comment_text="", context=None, strict=False):
    """Return (bool, reason) indicating whether an item is about the Russia–Ukraine war.

    strict=False (for filtering already-labelled comments):
        Checks post title + post text + previous comments + comment text.
    strict=True (for drawing 100% Russia–Ukraine unlabelled comments):
        Requires the POST TITLE itself (or a dedicated war subreddit) to clearly be about
        the Russia–Ukraine war, and rejects historical WWII/Soviet posts.
    """
    title = prep.clean(post_title or "")
    body = prep.clean(post_text or "")
    comment = prep.clean(comment_text or "")
    ctx_text = "\n".join(prep.clean(c.get("text") or "") for c in (context or []))

    # Dedicated Russia–Ukraine war subreddits
    if subreddit in WAR_SUBREDDITS:
        if HISTORICAL_RE.search(title) and not UKRAINE_RE.search(title):
            return False, "historical"
        return True, "war-subreddit"

    # Reject obvious historical posts unless title explicitly mentions current Ukraine war terms
    if HISTORICAL_RE.search(title) and not UNAMBIGUOUS_RE.search(title):
        return False, "historical"

    # Strict mode (unlabelled): require the post title itself to establish Russia–Ukraine war topic
    if strict:
        if UNAMBIGUOUS_RE.search(title):
            return True, "title-unambiguous"
        if UKRAINE_RE.search(title) and (RUSSIA_RE.search(title) or WAR_RE.search(title)):
            return True, "title-ua+ru/war"
        if PUTIN_RE.search(title) and re.search(r"\b(invad\w*|invasion|war)\b", title, re.I):
            return True, "title-putin+war"
        if WAR_MEGATHREAD_RE.search(title) and subreddit in {"AskARussian", "russia", "ukraine"}:
            return True, "title-war-megathread"
        return False, "off-topic-title"

    # Labeled mode: check title first, then title + post_text + context + comment
    if UNAMBIGUOUS_RE.search(title):
        return True, "title-unambiguous"
    if UKRAINE_RE.search(title) and (RUSSIA_RE.search(title) or WAR_RE.search(title)):
        return True, "title-ua+ru/war"
    if PUTIN_RE.search(title) and re.search(r"\b(invad\w*|invasion|war)\b", title, re.I):
        return True, "title-putin+war"
    if WAR_MEGATHREAD_RE.search(title) and subreddit in {"AskARussian", "russia", "ukraine"}:
        return True, "title-war-megathread"

    combined = f"{title}\n{body}\n{ctx_text}\n{comment}"
    if UNAMBIGUOUS_RE.search(combined):
        return True, "text-unambiguous"
    if UKRAINE_RE.search(combined) and (RUSSIA_RE.search(combined) or WAR_RE.search(combined)):
        return True, "text-ua+ru/war"
    if PUTIN_RE.search(combined) and re.search(r"\b(invad\w*|invasion|war)\b", combined, re.I):
        return True, "text-putin+war"
    if subreddit in {"AskARussian", "russia", "ukraine"} and RUSSIA_RE.search(title) and WAR_RE.search(combined):
        return True, "sub-ru+war"
    return False, "off-topic"


# ============================================================ drawing 100% RU-UA unlabelled

def draw_unlabelled_war(subs, n, seed, start, end, exclude, min_words=25, max_words=300):
    """Draw n new unlabelled comments per subreddit strictly from Russia–Ukraine war threads."""
    out = []
    for sub in subs:
        path = db_path(sub)
        if not os.path.exists(path):
            print(f"  r/{sub}: not indexed, skipped")
            continue
        con = sqlite3.connect(path)
        con.create_function(
            "rnk", 1,
            lambda cid: int(hashlib.sha1(f"{seed}:{cid}".encode()).hexdigest()[:12], 16),
            deterministic=True,
        )
        sql = (
            "SELECT c.id, c.link, c.parent, c.author, c.body, c.score, c.controv, c.created, p.title, p.selftext "
            "FROM comments c LEFT JOIN posts p ON p.id = c.link "
            "WHERE c.created >= ? AND c.created < ? AND c.body NOT IN ('[deleted]', '[removed]', '') "
            "AND length(c.body) BETWEEN ? AND ? ORDER BY rnk(c.id)"
        )
        got = 0
        print(f"  r/{sub}: drawing {n} war-only comments …", flush=True)
        for row in con.execute(sql, (start, end, min_words * 2, max_words * 30)):
            cid, link, parent, author, body, score, controv, created, title, selftext = row
            if cid in exclude or not author or BOT_RE.search(author) or author == "[deleted]":
                continue
            ok, reason = is_ru_ua_war(sub, title, selftext, body, strict=True)
            if not ok:
                continue
            if not (min_words <= words_no_quotes(body) <= max_words) or not is_mostly_latin(body):
                continue
            out.append({
                "comment_id": cid, "subreddit": sub, "link_id": link, "parent_id": parent,
                "post_title": title or "", "author": author, "text": body,
                "post_text": selftext if (selftext or "").strip() not in DELETED else None,
                "context": prep.thread_context(con, link, parent), "score": score,
                "controversiality": controv, "created": created,
                "group": "unlabelled", "filter_reason": reason,
            })
            got += 1
            if got >= n:
                break
        con.close()
    return out


# ============================================================ main

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=os.path.join(ROOT, "data", "v1_war_only"))
    ap.add_argument("--max-context", type=int, default=4)
    ap.add_argument("--context-chars", type=int, default=600)
    ap.add_argument("--post-chars", type=int, default=800)
    ap.add_argument("--disagreements", choices=["drop", "neutral-loses"], default="drop")
    ap.add_argument("--val", type=float, default=0.10)
    ap.add_argument("--test", type=float, default=0.25)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--strict-labeled", action="store_true",
                    help="also require strict post-title match on labelled comments")
    ap.add_argument("--unlabelled", type=int, default=50,
                    help="draw N new 100%% Russia–Ukraine war comments per subreddit (0 = skip)")
    ap.add_argument("--unlabelled-seed", default="lora-ru-ua-1",
                    help="change it to draw a different batch")
    args = ap.parse_args()

    with open(LABELS_FILE, encoding="utf-8") as f:
        labels = json.load(f)["labels"]
    label_names = {l["name"] for l in labels}
    with open(SAMPLE_FILE, encoding="utf-8") as f:
        sample = json.load(f)
    items = {it["comment_id"]: it for it in sample["items"]}
    sys_msg = prep.system_prompt(labels)

    annotations = prep.load_annotations()
    kept, dropped, disagreements = [], [], []
    kept_by_sub, dropped_by_sub, reasons = Counter(), Counter(), Counter()

    for cid, recs in sorted(annotations.items()):
        label, why = prep.resolve(recs, args.disagreements)
        first = next(iter(recs.values()))
        item = items.get(cid) or prep.item_from_index(first["subreddit"], cid)
        if item is None:
            item = {
                "comment_id": cid, "subreddit": first["subreddit"], "link_id": first.get("link_id"),
                "post_title": first.get("post_title"), "author": first.get("author"),
                "text": first["text"], "context": [],
            }
        item = {**item, "group": item.get("group", "outside-sample")}

        ok, filter_why = is_ru_ua_war(
            item["subreddit"], item.get("post_title"), item.get("post_text"), item.get("text"),
            context=item.get("context"), strict=args.strict_labeled,
        )
        if not ok:
            dropped_by_sub[item["subreddit"]] += 1
            dropped.append({
                "comment_id": cid, "subreddit": item["subreddit"], "label": label,
                "resolution": why, "filter_reason": filter_why,
                "post_title": prep.clean(item.get("post_title")),
                "text": prep.clean(item.get("text")),
            })
            continue

        kept_by_sub[item["subreddit"]] += 1
        reasons[why] += 1
        if label is None:
            if why == "disagree":
                ex = prep.make_example(item, sys_msg, args)
                ex["meta"]["labels"] = {a: r["label"] for a, r in recs.items()}
                disagreements.append(ex)
            continue
        if label not in label_names:
            continue
        ex = prep.make_example(item, sys_msg, args, label)
        ex["meta"]["annotators"] = sorted(recs)
        ex["meta"]["agreement"] = why
        ex["meta"]["filter_reason"] = filter_why
        kept.append(ex)

    split = prep.stratified_split(kept, args.val, args.test, args.seed)

    os.makedirs(args.out, exist_ok=True)
    all_labeled = []
    for name, rows in split.items():
        prep.write_jsonl(os.path.join(args.out, f"{name}.jsonl"), rows)
        for r in rows:
            all_labeled.append({**r, "meta": {**r["meta"], "split": name}})
    prep.write_jsonl(os.path.join(args.out, "disagreements.jsonl"), disagreements)
    for r in disagreements:
        all_labeled.append({**r, "label": None, "meta": {**r["meta"], "split": "disagreement"}})
    all_labeled.sort(key=lambda r: (r["meta"]["subreddit"], r["meta"]["comment_id"]))
    prep.write_jsonl(os.path.join(args.out, "all_labeled_v1_war_only.jsonl"), all_labeled)
    prep.write_jsonl(os.path.join(args.out, "dropped_offtopic_v1.jsonl"), dropped)

    unl = []
    unl_path = os.path.join(args.out, "unlabelled.jsonl")
    if args.unlabelled > 0:
        st = sample["settings"]["filters"]
        start, end = parse_date(st["period_start"]), parse_date(st["period_end"])
        print("Drawing 100% Russia–Ukraine war unlabelled comments …")
        raw_unl = draw_unlabelled_war(
            sample["settings"]["subreddits"], args.unlabelled, args.unlabelled_seed,
            start, end, exclude=set(annotations) | set(items),
        )
        unl = [prep.make_example(it, sys_msg, args) for it in raw_unl]
        prep.write_jsonl(unl_path, unl)
    elif os.path.exists(unl_path):
        with open(unl_path, encoding="utf-8") as f:
            unl = [json.loads(l) for l in f if l.strip()]

    prep.export_hf(os.path.join(args.out, "hf"), split, unl)

    stats = {
        "annotated_total": len(annotations),
        "kept_war_related": sum(kept_by_sub.values()),
        "dropped_off_topic": len(dropped),
        "kept_by_subreddit": dict(sorted(kept_by_sub.items())),
        "dropped_by_subreddit": dict(sorted(dropped_by_sub.items())),
        "resolution_kept": dict(reasons),
        "splits": {k: {"n": len(v), "labels": dict(Counter(r["label"] for r in v))} for k, v in split.items()},
        "disagreements": len(disagreements),
        "unlabelled": len(unl),
    }
    with open(os.path.join(args.out, "stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=1, ensure_ascii=False)
    print(json.dumps(stats, indent=1, ensure_ascii=False))
    print(f"→ {os.path.relpath(args.out, ROOT)}/")


if __name__ == "__main__":
    main()
