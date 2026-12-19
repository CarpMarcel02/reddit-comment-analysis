"""Train / Active Learning & Keyword Hunt builder.

Stores newly labelled training comments in:
  annotations/train_extra.jsonl     one JSON object per line (full context + label + metadata + source)
  annotations/train_skipped.json    skipped comment_ids so they are never shown again

Strictly excludes all comments in TrainingStep/test.jsonl, annotations/test_extra.jsonl,
TrainingStep/val.jsonl, TrainingStep/train.jsonl, and prior annotator files so there is
ZERO data leakage between Train and the isolated Test Set.
"""

import csv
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
from .testset import (
    STUDY_SUBS,
    TEST_EXTRA_FILE,
    TRAINING_STEP_DIR,
    _is_war_related,
    _read_jsonl,
    _write_jsonl,
)

TRAIN_EXTRA_FILE = os.path.join(config.ANNOT_DIR, "train_extra.jsonl")
TRAIN_SKIPPED_FILE = os.path.join(config.ANNOT_DIR, "train_skipped.json")
TO_CHECK_CSV = os.path.join(config.ROOT_DIR, "Training", "to_check.csv")

CLASS_NAMES = [
    "Neutral / Non-propaganda",
    "Name Calling / Ad Hominem",
    "Whataboutism / Distraction",
    "Appeal to Fear / Catastrophizing",
]

DEFAULT_CLASS_TARGETS = {
    "Neutral / Non-propaganda": 80,
    "Name Calling / Ad Hominem": 35,
    "Whataboutism / Distraction": 25,
    "Appeal to Fear / Catastrophizing": 25,
}

HUNT_PATTERNS = {
    "fear": re.compile(
        r"\b("
        r"ww3|wwiii|world\s+war\s*(3|iii)|apocalyp\w*|armageddon|end\s+of\s+the\s+world|"
        r"we\s+are\s+(all\s+)?(doomed|dead|fucked|screwed)|how\s+fucked|all\s+going\s+to\s+die|millions\s+(will\s+die|of\s+refugees|dead)|"
        r"extinction|darkest\s+(year|days|times)|catastroph\w*|"
        r"invad\w*\s+(poland|baltics|europe|nato|finland|moldova)|won'?t\s+stop\s+at\s+ukraine|next\s+target|we\s+are\s+next|"
        r"freeze\s+to\s+death|famine|starvation|starving\s+to\s+death|economic\s+collapse|collapse\s+of\s+europe|"
        r"poverty|destruction|ruin(ed|ing|s)?|devastat\w*|nightmare|disaster|chaos|recession|hyperinflation|"
        r"brink\s+of\s+(war|disaster|collapse)|point\s+of\s+no\s+return|total\s+war|bloodbath|doomsday|slaughter|"
        r"terrifying|horrifying|sleepwalking\s+into|existential\s+threat|wipe\s+(us|them|europe|ukraine|\w+)\s+out(\s+of\s+existence)?|"
        r"burn\s+the\s+world|wake\s+up\s+(people|everyone|sheeple)|destroy\s+(civilization|humanity|the\s+west|europe|ukraine|russia)|"
        r"threat\s+to\s+(humanity|the\s+world|europe)|unleashed|war\s+readiness|coming\s+for\s+us"
        r")\b",
        re.I,
    ),
    "whataboutism": re.compile(
        r"\b("
        r"what\s+about|whatabout\w*|double\s+standard\w*|hypocri\w*|"
        r"iraq|afghanistan|libya|yugoslavia|serbia|belgrade|kosovo|syria|vietnam|yemen|palestine|gaza|"
        r"nato\s+(bombed|invaded|expanded|expansion)|us\s+(invaded|bombed|did\s+the\s+same)|"
        r"where\s+were\s+(you|the\s+sanctions)|nobody\s+(cared|sanctioned|talked)\s+when|"
        r"western\s+(imperialism|crimes|propaganda|hypocrisy)"
        r")\b",
        re.I,
    ),
    "name_calling": re.compile(
        r"\b("
        r"orcs?|vatnik\w*|putler|ruzzia\w*|tankie\w*|shill\w*|bootlicker\w*|brainwashed|"
        r"fascist\w*|nazi\w*|subhuman|savages?|barbarian\w*|moron\w*|idiot\w*|clown\w*|troll\w*"
        r")\b",
        re.I,
    ),
}

# Case-sensitive CAPS LOCK shouting (3+ consecutive ALL-CAPS words of 3+ letters, e.g. "WE ARE ALL DOOMED")
CAPS_SHOUT_RE = re.compile(r"\b[A-Z]{3,}\s+[A-Z]{3,}\s+[A-Z]{3,}\b")

_lock = threading.RLock()


def _load_skipped():
    if not os.path.exists(TRAIN_SKIPPED_FILE):
        return set()
    try:
        with open(TRAIN_SKIPPED_FILE, encoding="utf-8") as f:
            return set(json.load(f))
    except Exception:
        return set()


def _save_skipped(ids):
    os.makedirs(os.path.dirname(TRAIN_SKIPPED_FILE), exist_ok=True)
    tmp = TRAIN_SKIPPED_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(sorted(ids), f, indent=2)
    os.replace(tmp, TRAIN_SKIPPED_FILE)


def _existing_train_rows():
    return _read_jsonl(os.path.join(TRAINING_STEP_DIR, "train.jsonl"))


def _extra_train_rows():
    return _read_jsonl(TRAIN_EXTRA_FILE)


def _excluded_ids(include_unlabelled=False):
    """IDs that must never be drawn into Train (protects Test/Val and avoids duplicates)."""
    ids = _load_skipped()

    files = ["train.jsonl", "val.jsonl", "test.jsonl"]
    if include_unlabelled:
        files.append("unlabelled.jsonl")
    for fname in files:
        for r in _read_jsonl(os.path.join(TRAINING_STEP_DIR, fname)):
            cid = (r.get("meta") or {}).get("comment_id") or r.get("comment_id")
            if cid:
                ids.add(cid)

    # Never touch anything in annotations/test_extra.jsonl
    for r in _read_jsonl(TEST_EXTRA_FILE):
        if r.get("comment_id"):
            ids.add(r["comment_id"])

    # Already labelled in train_extra.jsonl
    for r in _extra_train_rows():
        if r.get("comment_id"):
            ids.add(r["comment_id"])

    # Already annotated in annotators/*.jsonl (to avoid duplicating old annotations)
    if os.path.isdir(config.ANNOTATORS_DIR):
        for fname in os.listdir(config.ANNOTATORS_DIR):
            if fname.endswith(".jsonl"):
                for r in _read_jsonl(os.path.join(config.ANNOTATORS_DIR, fname)):
                    if r.get("comment_id"):
                        ids.add(r["comment_id"])

    return ids


def _load_csv_rows():
    if not os.path.exists(TO_CHECK_CSV):
        return []
    with open(TO_CHECK_CSV, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def get_status(target_rare=25):
    """Class countdowns + Subreddit x Class matrix for combined Train (train.jsonl + train_extra.jsonl)."""
    t_rare = max(5, min(200, int(target_rare or 25)))
    targets = {
        "Neutral / Non-propaganda": DEFAULT_CLASS_TARGETS["Neutral / Non-propaganda"],
        "Name Calling / Ad Hominem": max(35, t_rare),
        "Whataboutism / Distraction": t_rare,
        "Appeal to Fear / Catastrophizing": t_rare,
    }

    with _lock:
        existing = _existing_train_rows()
        extra = _extra_train_rows()
        skipped = _load_skipped()

    by_class_base = {c: 0 for c in CLASS_NAMES}
    by_class_added = {c: 0 for c in CLASS_NAMES}
    matrix = {s: {c: 0 for c in CLASS_NAMES} for s in STUDY_SUBS}

    for r in existing:
        lbl = r.get("label")
        sub = (r.get("meta") or {}).get("subreddit")
        if lbl in by_class_base:
            by_class_base[lbl] += 1
        if sub in matrix and lbl in matrix[sub]:
            matrix[sub][lbl] += 1

    for r in extra:
        lbl = r.get("label")
        sub = r.get("subreddit")
        if lbl in by_class_added:
            by_class_added[lbl] += 1
        if sub in matrix and lbl in matrix[sub]:
            matrix[sub][lbl] += 1

    classes = []
    for c in CLASS_NAMES:
        base = by_class_base[c]
        added = by_class_added[c]
        done = base + added
        tgt = targets[c]
        classes.append({
            "name": c,
            "existing": base,
            "added": added,
            "done": done,
            "target": tgt,
            "remaining": max(0, tgt - done),
        })

    subreddits = []
    for s in STUDY_SUBS:
        counts = matrix[s]
        subreddits.append({
            "subreddit": s,
            "indexed": os.path.exists(db_path(s)),
            "counts": counts,
            "total": sum(counts.values()),
        })

    # CSV queue stats
    excluded = _excluded_ids(include_unlabelled=False)
    csv_rows = _load_csv_rows()
    csv_open = [r for r in csv_rows if r.get("comment_id") not in excluded]
    csv_uncertain = sum(1 for r in csv_open if float(r.get("confidence") or 1) < 0.80)
    csv_what = sum(1 for r in csv_open if float(r.get("Whataboutism / Distraction") or 0) >= 0.15)
    csv_fear = sum(1 for r in csv_open if float(r.get("Appeal to Fear / Catastrophizing") or 0) >= 0.15)

    recent = [
        {
            "comment_id": r["comment_id"],
            "subreddit": r["subreddit"],
            "label": r["label"],
            "source": r.get("source", "train"),
            "text": (r.get("text") or "")[:140],
        }
        for r in reversed(extra[-15:])
    ]

    return {
        "target_rare": t_rare,
        "total_existing": len(existing),
        "total_added": len(extra),
        "total_combined": len(existing) + len(extra),
        "skipped_count": len(skipped),
        "classes": classes,
        "subreddits": subreddits,
        "csv_stats": {
            "total": len(csv_rows),
            "remaining": len(csv_open),
            "uncertain": csv_uncertain,
            "suspect_what": csv_what,
            "suspect_fear": csv_fear,
        },
        "recent": recent,
    }


def _hydrate_comment(sub, cid, fallback_text=""):
    """Fetch full thread context for a comment_id from cache/<sub>.sqlite."""
    path = db_path(sub)
    event_ts = parse_date(config.DEFAULT_EVENT_DATE)
    if os.path.exists(path):
        con = sqlite3.connect(path)
        try:
            sql = (
                "SELECT c.id, c.link, c.parent, c.author, c.body, c.score, c.controv, c.created, "
                "p.title, p.selftext, p.url, p.domain, p.image, p.video, p.thumb, p.is_self "
                "FROM comments c LEFT JOIN posts p ON p.id = c.link WHERE c.id = ?"
            )
            r = con.execute(sql, (cid,)).fetchone()
            if r:
                cid, link, parent, author, body, score, controv, created, title, selftext = r[:10]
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
        finally:
            con.close()

    return {
        "comment_id": cid,
        "subreddit": sub,
        "source_file": f"{sub}_comments.zst",
        "link_id": "",
        "post_title": "(context unavailable locally)",
        "post_text": None,
        "post_media": None,
        "parent_id": "",
        "context": [],
        "author": "?",
        "text": fallback_text,
        "score": 0,
        "controversiality": 0,
        "created": 0,
        "period": "",
    }


def next_from_csv(mode="uncertain", sub="", target_rare=25):
    """Get the next unlabelled comment from Training/to_check.csv."""
    status = get_status(target_rare)
    excluded = _excluded_ids(include_unlabelled=False)
    rows = _load_csv_rows()

    allowed_subs = {s.strip() for s in (sub or "").split(",") if s.strip()}

    candidates = []
    for r in rows:
        cid = r.get("comment_id")
        if not cid or cid in excluded:
            continue
        if allowed_subs and r.get("subreddit") not in allowed_subs:
            continue
        conf = float(r.get("confidence") or 1.0)
        p_what = float(r.get("Whataboutism / Distraction") or 0.0)
        p_fear = float(r.get("Appeal to Fear / Catastrophizing") or 0.0)
        if mode == "uncertain" and conf >= 0.80:
            continue
        if mode == "whataboutism" and p_what < 0.15:
            continue
        if mode == "fear" and p_fear < 0.10:
            continue
        candidates.append((r, conf, p_what, p_fear))

    if mode == "whataboutism":
        candidates.sort(key=lambda x: -x[2])
    elif mode == "fear":
        candidates.sort(key=lambda x: -x[3])
    else:
        candidates.sort(key=lambda x: x[1])

    if not candidates:
        return {"item": None, "remaining_in_filter": 0, "status": status}

    r = candidates[0][0]
    item = _hydrate_comment(r["subreddit"], r["comment_id"], r.get("text", ""))
    item["source"] = "csv_al"
    item["model_hint"] = {
        "pred": r.get("pred", ""),
        "confidence": float(r.get("confidence") or 0),
        "margin": float(r.get("margin") or 0),
        "probs": {
            "Neutral": float(r.get("Neutral / Non-propaganda") or 0),
            "Name Calling": float(r.get("Name Calling / Ad Hominem") or 0),
            "Whataboutism": float(r.get("Whataboutism / Distraction") or 0),
            "Appeal to Fear": float(r.get("Appeal to Fear / Catastrophizing") or 0),
        },
    }
    return {"item": item, "remaining_in_filter": len(candidates), "status": status}


def _hunt_in_sub(sub, excluded, regex, war_only=True, limit_probes=60, extra_regex=None):
    """Search for matching comments in one subreddit's SQLite index."""
    path = db_path(sub)
    if not os.path.exists(path):
        return []

    start_ts = parse_date(config.DEFAULT_PERIOD_START)
    end_ts = parse_date(config.DEFAULT_PERIOD_END)
    event_ts = parse_date(config.DEFAULT_EVENT_DATE)

    con = sqlite3.connect(path)
    try:
        row = con.execute("SELECT MIN(rowid), MAX(rowid) FROM comments").fetchone()
        if not row or row[0] is None or row[1] is None:
            return []
        min_id, max_id = row[0], row[1]

        found = []
        seen_local = set()
        for _ in range(limit_probes):
            probe = random.randint(min_id, max_id)
            sql = (
                "SELECT c.id, c.link, c.parent, c.author, c.body, c.score, c.controv, c.created, "
                "p.title, p.selftext, p.url, p.domain, p.image, p.video, p.thumb, p.is_self "
                "FROM comments c LEFT JOIN posts p ON p.id = c.link "
                "WHERE c.rowid >= ? AND c.created >= ? AND c.created < ? "
                "AND c.body NOT IN ('[deleted]', '[removed]', '') "
                "AND length(c.body) BETWEEN 50 AND 6000 "
                "LIMIT 120"
            )
            batch = con.execute(sql, (probe, start_ts, end_ts)).fetchall()
            random.shuffle(batch)
            for r in batch:
                cid, link, parent, author, body, score, controv, created, title, selftext = r[:10]
                if cid in excluded or cid in seen_local:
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
                m = None
                if regex:
                    m = regex.search(body or "")
                    if not m and extra_regex:
                        m = extra_regex.search(body or "")
                    if not m:
                        continue
                seen_local.add(cid)
                media = dict(zip(POST_MEDIA_KEYS, r[10:]))
                body_text = (selftext or "").strip()
                found.append({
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
                    "matched_term": m.group(0) if m else None,
                })
                if len(found) >= 1:
                    return found
        return found
    finally:
        con.close()


def hunt_comment(query="", preset="", sub="", war_only=True, target_rare=25):
    """Draw a candidate comment matching a manual keyword query or an assist preset (fear / whataboutism / name_calling)."""
    status = get_status(target_rare)
    excluded = _excluded_ids(include_unlabelled=False)

    regex = None
    if query.strip():
        terms = [t.strip() for t in re.split(r"[,;]+", query) if t.strip()]
        if terms:
            regex = re.compile("|".join(re.escape(t) for t in terms), re.I)
    elif preset in HUNT_PATTERNS:
        regex = HUNT_PATTERNS[preset]

    requested = [s.strip() for s in (sub or "").split(",") if s.strip() in STUDY_SUBS]
    subs = requested if requested else [s for s in STUDY_SUBS if os.path.exists(db_path(s))]
    random.shuffle(subs)

    extra_regex = CAPS_SHOUT_RE if (not query.strip() and preset == "fear") else None

    for s in subs:
        if s not in STUDY_SUBS:
            continue
        hits = _hunt_in_sub(s, excluded, regex, war_only=war_only, extra_regex=extra_regex)
        if hits:
            it = hits[0]
            it["source"] = f"hunt:{preset or 'manual'}"
            return {"item": it, "status": status}

    return {"item": None, "status": status}


def pick_comment(sub, comment_id, target_rare=25):
    """Switch the active Train card to a specific comment_id (e.g. a fishy parent comment in the thread)."""
    cid = str(comment_id or "").strip()
    if not cid or sub not in STUDY_SUBS:
        raise ValueError("Invalid subreddit or comment_id.")
    status = get_status(target_rare)
    excluded = _excluded_ids(include_unlabelled=False)
    if cid in excluded:
        raise ValueError("This comment is already in Test, Val, Train, or Skipped — cannot duplicate it.")
    item = _hydrate_comment(sub, cid)
    item["source"] = "thread_pick"
    return {"item": item, "status": status}


def save_label(data):
    """Save a newly labelled training comment to annotations/train_extra.jsonl."""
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
        "source": item.get("source", "train_al"),
        "annotator": annotator,
        "label_id": lbl["id"],
        "label": lbl["name"],
        "note": note,
        "updated": now,
    }

    with _lock:
        rows = [r for r in _extra_train_rows() if r.get("comment_id") != cid]
        rows.append(record)
        _write_jsonl(TRAIN_EXTRA_FILE, rows)

    return {"saved": record, "status": get_status(data.get("target_rare", 25))}


def skip_comment(data):
    cid = str(data.get("comment_id") or "").strip()
    if not cid:
        raise ValueError("Missing comment_id.")
    with _lock:
        skipped = _load_skipped()
        skipped.add(cid)
        _save_skipped(skipped)
    return {"skipped": cid, "status": get_status(data.get("target_rare", 25))}


def delete_label(comment_id, target_rare=25):
    cid = str(comment_id or "").strip()
    with _lock:
        rows = [r for r in _extra_train_rows() if r.get("comment_id") != cid]
        _write_jsonl(TRAIN_EXTRA_FILE, rows)
    return {"deleted": cid, "status": get_status(target_rare)}
