"""Build a self-contained review from the scored clips and Qt replay captures."""

import base64
import csv
import sys
from html import escape
from pathlib import Path
from string import Template

from score import SOURCES, read_pair, aggregate, wer


def build(root):
    here = Path(__file__).parent
    with (root / "scores.csv").open() as f:
        rows = list(csv.DictReader(f))
    with (here / "review.csv").open() as f:
        notes = {r["id"]: r for r in csv.DictReader(f)}
    cards = []
    for r in sorted(rows, key=lambda x: -float(x["wer_pct"])):
        tag = r["id"]
        n = notes[tag]
        at = float(r["review_s"])
        a, b = read_pair(root, tag)
        ref = " ".join(t for l, h, t in a if l <= at < h)
        hyp = " ".join(t for l, h, t in b if l < at + 2 and h > at - 2)
        jpg = base64.b64encode((root / "replay" / (tag + ".jpg")).read_bytes()).decode()
        page, video, track = map(escape, SOURCES[tag])
        cards.append(f"""<details data-source="{r["publisher"]}"><summary>{r["publisher"]} · {escape(n["title"])} <b>{float(r["wer_pct"]):.2f}% WER</b></summary>
        <section><img src="data:image/jpeg;base64,{jpg}" alt="Player at {at} seconds"><div>
        <small>Publisher at {at} s</small><p>{escape(ref)}</p><small>Astra within ±2 s</small><p>{escape(hyp)}</p>
        <strong>{escape(n["result"])}</strong> · {escape(n["note"])}
        <p><a href="{page}">Source</a> · <a href="{video}#t={at}">Video</a> · <a href="{track}">Captions</a></p></div></section></details>""")

    def total(k):
        return sum(float(r[k]) for r in rows)

    template = Template((here / "report.template.html").read_text())
    (root / "report.html").write_text(
        template.substitute(
            cards="\n".join(cards),
            count=len(rows),
            words=aggregate(rows)[0],
            error=f"{wer(aggregate(rows)):.2f}",
            body=f"{wer(aggregate(rows, 'body_')):.2f}",
            timing=f"{200 * total('overlap_bins') / (total('ref_bins') + total('hyp_bins')):.2f}",
            duration=f"{total('seconds'):.1f}",
        )
    )


if __name__ == "__main__":
    build(Path(sys.argv[1]))
