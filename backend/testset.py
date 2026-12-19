"""Random, stratified Test Set builder (isolated from Train / Val / Active Learning).

Stores newly labelled test comments in:
  annotations/test_extra.jsonl     one JSON object per line (full context + label + metadata)
  annotations/test_skipped.json    skipped comment_ids so they are never shown again

Counts existing test comments from TrainingStep/test.jsonl (if present) so the UI shows
an accurate countdown per subreddit toward the target (default: 8 per subreddit = 64 total).
"""

import json
import os
import random
import re
import sqlite3
import threading
from datetime import datetime, timezone

from . import annotations, config
from .indexer import db_path, parse_date
from .sampling import (
    BOT_RE,
    DELETED,
    POST_MEDIA_KEYS,
    _clip,
    _context_chain,
    is_mostly_latin,
    words_no_quotes,
)

STUDY_SUBS = [
    "AskARussian",
    "CredibleDefense",
    "NonCredibleDefense",
    "UkraineRussiaReport",
    "UkrainianConflict",
    "geopolitics",
    "russia",
    "ukraine",
]

TEST_EXTRA_FILE = os.path.join(config.ANNOT_DIR, "test_extra.jsonl")
TEST_SKIPPED_FILE = os.path.join(config.ANNOT_DIR, "test_skipped.json")
TRAINING_STEP_DIR = os.path.join(config.ROOT_DIR, "TrainingStep")

# Broad Russia-Ukraine war topic filter (neutral wrt propaganda techniques, only filters off-topic threads)
WAR_TOPIC_RE = re.compile(
    r"\b("
    r"ukrain\w*|russia\w*|putin|zelensk\w*|kyiv|kiev|moscow|kremlin|donbas\w*|donetsk|luhansk|"
    r"crimea\w*|kharkiv|kherson|mariupol|bakhmut|odessa|belarus|lukashenko|wagner|prigozhin|"
    r"nato|azov|himars|javelin|bayraktar|mobiliz\w*|conscript\w*|sanction\w*|invad\w*|invasion|"
    r"frontline|artillery|shelling|ceasefire|annex\w*|separatist\w*|nord\s*stream|gazprom|"
    r"shoigu|lavrov|medvedev|peskov|buch[ai]|irpin|zaporizh\w*|chernobyl|rubles?"
    r")\b",
    re.I,
)

# Subreddits that are already ~100% about the Russia-Ukraine war
ALWAYS_WAR_SUBS = {"ukraine", "UkrainianConflict", "UkraineRussiaReport"}

_lock = threading.RLock()


def _read_jsonl(path):
    if not os.path.exists(path):
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    return out


def _write_jsonl(path, items):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        for it in items:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def _load_skipped():
    if not os.path.exists(TEST_SKIPPED_FILE):
        return set()
    try:
        with open(TEST_SKIPPED_FILE, encoding="utf-8") as f:
            return set(json.load(f))
    except Exception:
        return set()


def _save_skipped(ids):
    os.makedirs(os.path.dirname(TEST_SKIPPED_FILE), exist_ok=True)
    tmp = TEST_SKIPPED_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(sorted(ids), f, indent=2)
    os.replace(tmp, TEST_SKIPPED_FILE)


def _existing_test_rows():
    """Rows already in TrainingStep/test.jsonl."""
    return _read_jsonl(os.path.join(TRAINING_STEP_DIR, "test.jsonl"))


def _extra_test_rows():
    """Rows added via this Test Set UI (annotations/test_extra.jsonl)."""
    return _read_jsonl(TEST_EXTRA_FILE)


def _excluded_ids():
    """Every comment_id that must NOT be drawn (prevents any leakage with train/val/test/unlabelled/annotations)."""
    ids = _load_skipped()

    # TrainingStep splits
    for fname in ("train.jsonl", "val.jsonl", "test.jsonl", "unlabelled.jsonl"):
        for r in _read_jsonl(os.path.join(TRAINING_STEP_DIR, fname)):
            cid = (r.get("meta") or {}).get("comment_id") or r.get("comment_id")
            if cid:
                ids.add(cid)

    # All existing manual annotations
    if os.path.isdir(config.ANNOTATORS_DIR):
        for fname in os.listdir(config.ANNOTATORS_DIR):
            if fname.endswith(".jsonl"):
                for r in _read_jsonl(os.path.join(config.ANNOTATORS_DIR, fname)):
                    if r.get("comment_id"):
                        ids.add(r["comment_id"])

    # Already labelled in test_extra.jsonl or train_extra.jsonl (strict 2-way isolation)
    for extra_path in (TEST_EXTRA_FILE, os.path.join(config.ANNOT_DIR, "train_extra.jsonl")):
        for r in _read_jsonl(extra_path):
            if r.get("comment_id"):
                ids.add(r["comment_id"])

    return ids


def get_status(target_per_sub=8):
    """Per-subreddit countdown and combined Test Set class distribution."""
    target = max(1, min(100, int(target_per_sub or 8)))
    with _lock:
        existing = _existing_test_rows()
        extra = _extra_test_rows()
        skipped = _load_skipped()

    base_by_sub = {s: 0 for s in STUDY_SUBS}
    extra_by_sub = {s: 0 for s in STUDY_SUBS}
    by_label = {}

    for r in existing:
        sub = (r.get("meta") or {}).get("subreddit")
        if sub in base_by_sub:
            base_by_sub[sub] += 1
        lbl = r.get("label")
        if lbl:
            by_label[lbl] = by_label.get(lbl, 0) + 1

    for r in extra:
        sub = r.get("subreddit")
        if sub in extra_by_sub:
            extra_by_sub[sub] += 1
        lbl = r.get("label")
        if lbl:
            by_label[lbl] = by_label.get(lbl, 0) + 1

    subreddits = []
    total_done = 0
    total_remaining = 0
    for s in STUDY_SUBS:
        base = base_by_sub[s]
        added = extra_by_sub[s]
        done = base + added
        rem = max(0, target - done)
        total_done += min(done, target)
        total_remaining += rem
        subreddits.append({
            "subreddit": s,
            "indexed": os.path.exists(db_path(s)),
            "existing": base,
            "added": added,
            "done": done,
            "target": target,
            "remaining": rem,
        })

    recent = [
        {
            "comment_id": r["comment_id"],
            "subreddit": r["subreddit"],
            "label": r["label"],
            "annotator": r.get("annotator", ""),
            "text": (r.get("text") or "")[:140],
            "updated": r.get("updated", ""),
        }
        for r in reversed(extra[-15:])
    ]

    return {
        "target_per_sub": target,
        "total_target": target * len(STUDY_SUBS),
        "total_existing": len(existing),
        "total_added": len(extra),
        "total_combined": len(existing) + len(extra),
        "total_remaining": total_remaining,
        "skipped_count": len(skipped),
        "subreddits": subreddits,
        "by_label": by_label,
        "recent": recent,
    }


def _is_war_related(sub, title, body):
    if sub in ALWAYS_WAR_SUBS:
        return True
    return bool(WAR_TOPIC_RE.search(title or "") or WAR_TOPIC_RE.search(body or ""))


def _draw_one_from_sub(sub, excluded, war_only=True):
    """Fast random draw of 1 valid study-period comment from a subreddit's SQLite index."""
    path = db_path(sub)
    if not os.path.exists(path):
        return None

    start_ts = parse_date(config.DEFAULT_PERIOD_START)
    end_ts = parse_date(config.DEFAULT_PERIOD_END)
    event_ts = parse_date(config.DEFAULT_EVENT_DATE)

    con = sqlite3.connect(path)
    try:
        row = con.execute("SELECT MIN(rowid), MAX(rowid) FROM comments").fetchone()
        if not row or row[0] is None or row[1] is None:
            return None
        min_id, max_id = row[0], row[1]

        # Probe random slices in the table (super fast even on huge SQLite files)
        for _ in range(40):
            probe = random.randint(min_id, max_id)
            sql = (
                "SELECT c.id, c.link, c.parent, c.author, c.body, c.score, c.controv, c.created, "
                "p.title, p.selftext, p.url, p.domain, p.image, p.video, p.thumb, p.is_self "
                "FROM comments c LEFT JOIN posts p ON p.id = c.link "
                "WHERE c.rowid >= ? AND c.created >= ? AND c.created < ? "
                "AND c.body NOT IN ('[deleted]', '[removed]', '') "
                "AND length(c.body) BETWEEN 50 AND 6000 "
                "LIMIT 60"
            )
            candidates = con.execute(sql, (probe, start_ts, end_ts)).fetchall()
            random.shuffle(candidates)
            for r in candidates:
                cid, link, parent, author, body, score, controv, created, title, selftext = r[:10]
                if cid in excluded:
                    continue
                if not author or BOT_RE.search(author):
                    continue
                if (body or "").strip() in DELETED:
                    continue
                if not (25 <= words_no_quotes(body) <= 300):
                    continue
                if not is_mostly_latin(body):
                    continue
                if war_only and not _is_war_related(sub, title, body):
                    continue
                media = dict(zip(POST_MEDIA_KEYS, r[10:]))
                body_text = (selftext or "").strip()
                return {
                    "comment_id": cid,
                    "subreddit": sub,
                    "source_file": f"{sub}_comments.zst",
                    "link_id": link,
                    "post_title": title or "",
                    "post_text": _clip(body_text) if body_text not in DELETED else None,
                    "post_media": media,
                    "parent_id": parent,
                    "context": _context_chain(con, parent),
                    "author": author,
                    "text": body,
                    "score": score,
                    "controversiality": controv,
                    "created": created,
                    "period": "before" if created < event_ts else "after",
                }
        return None
    finally:
        con.close()


def next_comment(sub="", target_per_sub=8, war_only=True):
    """Return one random eligible comment (from `sub` if given, else weighted random from remaining subs)."""
    status = get_status(target_per_sub)
    excluded = _excluded_ids()

    if sub:
        if sub not in STUDY_SUBS:
            raise ValueError(f"Unknown subreddit: {sub}")
        item = _draw_one_from_sub(sub, excluded, war_only=war_only)
        return {"item": item, "status": status}

    needed = [s for s in status["subreddits"] if s["remaining"] > 0 and s["indexed"]]
    if not needed:
        # All targets met — allow drawing from any indexed study sub if user wants extra
        return {"item": None, "all_done": True, "status": status}

    # Weighted random choice by remaining count so subreddits with more remaining appear first
    pool = needed[:]
    while pool:
        weights = [s["remaining"] for s in pool]
        chosen = random.choices(pool, weights=weights, k=1)[0]
        item = _draw_one_from_sub(chosen["subreddit"], excluded, war_only=war_only)
        if item:
            return {"item": item, "all_done": False, "status": status}
        pool.remove(chosen)

    return {"item": None, "all_done": False, "status": status}


def save_label(data):
    """Save a newly labelled comment to annotations/test_extra.jsonl."""
    item = data.get("item") or {}
    cid = str(item.get("comment_id") or "").strip()
    sub = str(item.get("subreddit") or "").strip()
    annotator = " ".join(str(data.get("annotator") or "").split())
    label_id = int(data.get("label_id") or 0)
    note = str(data.get("note") or "").strip()

    if not cid or sub not in STUDY_SUBS:
        raise ValueError("Invalid comment item.")
    if not annotator:
        raise ValueError("Set your annotator name first (Labels page).")

    lbl = next((l for l in annotations.list_labels() if l["id"] == label_id), None)
    if not lbl:
        raise ValueError("Unknown label.")

    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    record = {
        "comment_id": cid,
        "subreddit": sub,
        "source_file": item.get("source_file", f"{sub}_comments.zst"),
        "link_id": item.get("link_id", ""),
        "post_title": item.get("post_title", ""),
        "post_text": item.get("post_text"),
        "parent_id": item.get("parent_id", ""),
        "context": item.get("context") or [],
        "author": item.get("author", ""),
        "text": item.get("text", ""),
        "score": item.get("score", 0),
        "controversiality": item.get("controversiality", 0),
        "created": item.get("created", 0),
        "period": item.get("period", ""),
        "annotator": annotator,
        "label_id": lbl["id"],
        "label": lbl["name"],
        "note": note,
        "updated": now,
    }

    with _lock:
        rows = [r for r in _extra_test_rows() if r.get("comment_id") != cid]
        rows.append(record)
        _write_jsonl(TEST_EXTRA_FILE, rows)

    return {"saved": record, "status": get_status(data.get("target_per_sub", 8))}


def skip_comment(data):
    """Record a skipped comment_id so it is never shown again."""
    cid = str(data.get("comment_id") or "").strip()
    if not cid:
        raise ValueError("Missing comment_id.")
    with _lock:
        skipped = _load_skipped()
        skipped.add(cid)
        _save_skipped(skipped)
    return {"skipped": cid, "status": get_status(data.get("target_per_sub", 8))}


def delete_label(comment_id, target_per_sub=8):
    """Remove a comment from annotations/test_extra.jsonl."""
    cid = str(comment_id or "").strip()
    with _lock:
        rows = [r for r in _extra_test_rows() if r.get("comment_id") != cid]
        _write_jsonl(TEST_EXTRA_FILE, rows)
    return {"deleted": cid, "status": get_status(target_per_sub)}
