# English caption benchmark

The recovered build processed **17 opening excerpts** from three publishers, totaling 1,050.641 seconds. Each excerpt ends at the first publisher cue ending at or after 60 seconds. [Sources](sources.json) lists each page, MP4 and reference caption URL. The [score table](scores.csv) includes SHA-256 hashes, timings and raw edit counts. Download [report.html](report.html) to inspect sampled frames and compare the text.

| Publisher | Videos | Reference words | Edits | Word error rate |
|---|---:|---:|---:|---:|
| Harvard CS50 | 6 | 1,166 | 64 | 5.49% |
| MIT OpenCourseWare | 10 | 1,367 | 102 | 7.46% |
| W3C WAI | 1 | 119 | 9 | 7.56% |
| All | 17 | 2,652 | 175 | **6.60%** |

The 175 edits comprise 83 substitutions, 36 deletions and 56 insertions. Subtracting WER from 100% gives 93.40%. This measure penalizes insertions and does not measure the percentage of correct subtitle lines. The literal word error rate was 6.84%. Removing eight repeated MIT introductions through the first occurrence of ocw.mit.edu yielded **7.56%** WER on 2,288 words. Speech caption timing F1 was **90.63%**.

## Interpretation

- The publisher tracks were independent of the model. Their authorship and verbatim accuracy could not be verified. CS50 shares a speaker and the MIT lectures repeat material. This sample favors English educational speech.
- FFmpeg retained only video and audio. The Qt run had no reference input. Scoring cleaned tags, speaker labels and selected sound annotations, normalized English with whisper-normalizer and computed edit distance separately for each video. Corpus WER divides total edits by total reference words. The literal comparison lowercases text, removes apostrophes and splits on non-alphanumeric characters.
- Timing F1 equals twice the overlapping occupied 100 ms bins divided by the sum of reference and generated occupied bins. It measures caption presence, independent of wording. Sound label accuracy was outside this evaluation.
- [Manual review](review.csv) compared the active reference phrase with Astra cues overlapping ±2 seconds around the midpoint of the first generated speech cue starting at or after 25 seconds. Ten matched, four changed wording, one had a spelling difference, one had a number formatting issue and one was delayed. This is one visual spot check per clip. WER uses all speech in the excerpts.
- Generation took 47.276 s in total with playback paused and one player reused, about 22.22× media speed. This excludes downloads and media loading. It does not establish live latency.
- Historical comparison from the previous workspace on the same selection yielded 6.83% WER, 7.78% without the repeated intros and 90.29% timing F1. The old artifacts were lost. Differences between runs cannot be attributed to a specific change.

## Reproduce

After the top-level setup, install curl and run from the repository root with a fresh output directory. The preparation step requires network access. Subsequent steps use local files.

```sh
python -m pip install -r benchmarks/cc/requirements.txt
export HF_HUB_OFFLINE=1 OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=1 QT_QPA_PLATFORM=offscreen
work=$(mktemp -d)
echo "$work"
python benchmarks/cc/prepare.py "$work"
python benchmarks/cc/run.py "$work"
python benchmarks/cc/replay.py "$work"
python benchmarks/cc/score.py "$work"
python benchmarks/cc/report.py "$work"
```

The output includes clips, references, generated SRT and DSRT files, JSON measurements, replay screenshots, scores.csv and report.html. Review notes in the HTML are fixed observations from the published run. Recheck the sampled phrases when comparing new outputs. Source videos, full reference files and model weights are downloaded separately.

This run used PySide6 6.8.3, faster-whisper 1.2.1, CTranslate2 4.9.3, ai-edge-litert 2.4.1 and NumPy 2.5.5 with tiny.en on CPU and eight-second chunks. Model versions, libraries, upstream files and hardware can affect results.
