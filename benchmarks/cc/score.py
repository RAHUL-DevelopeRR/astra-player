"""Offline, per-video edit distance. Never align text across different clips."""

import csv
import hashlib
import html
import json
import re
import sys
from pathlib import Path

import jiwer
from whisper_normalizer.english import EnglishTextNormalizer

from prepare import SOURCES, captions

norm = EnglishTextNormalizer()


def clean(text):
    text = html.unescape(re.sub("<[^>]*>", "", text)).replace(">>", "")
    text = re.sub(r"^\s*[A-Z][A-Z .-]+:\s*", "", text)
    return (
        re.sub(r"\[(?:MUSIC PLAYING|LAUGHTER)\]", "", text)
        .replace("[?", "")
        .replace("?]", "")
        .strip()
    )


def literal(text):
    return " ".join(
        re.findall(r"[a-z0-9]+", text.lower().replace("’", "").replace("'", ""))
    )


def counts(a, b):
    result = jiwer.process_words(a, b)
    return (len(a.split()), result.substitutions, result.deletions, result.insertions)


def wer(c):
    return sum(c[1:]) / c[0] * 100


def read_pair(root, tag):
    ref = root / "ref" / (tag + Path(SOURCES[tag][2]).suffix)
    a = [(l, r, clean(t)) for l, r, t in captions(ref) if clean(t)]
    b = [
        (q["start"], q["end"], q["text"])
        for q in map(
            json.loads, (root / "out" / (tag + ".dsrt")).read_text().splitlines()
        )
        if q["text"]
    ]
    return a, b


def without_intro(t):
    if "ocw.mit.edu" not in t.lower():
        raise ValueError("Check intro alignment: " + t[:350])
    return re.split("ocw[.]mit[.]edu", t, 1, flags=re.I)[1]


def evaluate(root, tag):
    info = json.loads((root / "out" / (tag + ".json")).read_text())
    pair = read_pair(root, tag)
    texts = [" ".join(q[2] for q in p) for p in pair]
    body = texts
    if tag.startswith("mit") and not tag.startswith("mit06_"):
        body = list(map(without_intro, texts))
    sets = [
        counts(*map(norm, texts)),
        counts(*map(literal, texts)),
        counts(*map(norm, body)),
    ]

    def occupied(cues):
        return {
            i
            for i in range(round(info["duration"] * 10))
            if any(s <= (i + 0.5) / 10 < e for s, e, t in cues)
        }

    ref, hyp = map(occupied, pair)
    publisher = "MIT" if tag.startswith("mit") else "W3C" if tag == "wai" else "CS50"
    row = dict(
        id=tag,
        publisher=publisher,
        seconds=info["duration"],
        first_chunk_s=info["first"],
        processing_s=info["elapsed"],
        review_s=info["check"],
    )
    for prefix, c in zip(["", "literal_", "body_"], sets):
        row.update({prefix + k: v for k, v in zip(["words", "sub", "del", "ins"], c)})
        row[prefix + "wer_pct"] = round(wer(c), 3)
    row.update(
        ref_bins=len(ref),
        hyp_bins=len(hyp),
        overlap_bins=len(ref & hyp),
        timing_f1_pct=round(200 * len(ref & hyp) / (len(ref) + len(hyp)), 3),
        clip_sha256=info["sha256"],
        ref_sha256=hashlib.sha256(
            (root / "ref" / (tag + Path(SOURCES[tag][2]).suffix)).read_bytes()
        ).hexdigest(),
        page=SOURCES[tag][0],
    )
    return row


def aggregate(rows, prefix=""):
    return [
        sum(int(r[prefix + k]) for r in rows) for k in ["words", "sub", "del", "ins"]
    ]


def main(root):
    rows = [evaluate(root, tag) for tag in sorted(SOURCES)]
    with (root / "scores.csv").open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    for r in rows:
        print(r["id"], r["words"], r["wer_pct"], r["body_wer_pct"], r["timing_f1_pct"])
    for group in ["All", "MIT", "CS50", "W3C"]:
        sample = [r for r in rows if group == "All" or r["publisher"] == group]
        for prefix in ["", "literal_", "body_"]:
            c = aggregate(sample, prefix)
            print(group, prefix, c, round(wer(c), 3))


if __name__ == "__main__":
    main(Path(sys.argv[1]))
