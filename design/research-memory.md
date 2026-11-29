# Research Memory

Status: design, not implemented.

A place for what the system has learned about *research directions*, as opposed
to what any single run measured.

## Problem

Factor mining currently produces a hypothesis, a mechanism, a measured IC and a
verdict, writes them to `report.json`, and stops. A refuted idea therefore lives
exactly as long as the job directory. Delete the run and the finding goes with
it; the next propose call has no way to know the idea was already tried.

The first fix — recording every hypothesis as a research artifact — is wrong in
the other direction. Measured over the archive: 14 runs produced 20 artifacts.
At ten runs a day that is roughly 5000 rows a year, each one a near-duplicate of
another saying "tested the volatility reversion idea again, still -0.004". That
is accumulation, not learning.

The unit worth keeping is the **mechanism**, not the hypothesis:

```
theme: volatility                         11 values, too coarse to be a record
  mechanism: idiosyncratic volatility      ~6 per theme, this is the record
    hypothesis: "20-day Parkinson range    one run, belongs in report.json only
      relative to close variance ..."
```

A mechanism accumulates several tests and ends with one verdict. One artifact
per mechanism means a bounded library — dozens of rows, not thousands — and that
bounded set is what can be handed to a model on every run.

## Goals

1. Store conclusions at mechanism granularity, deduplicated by mechanism.
2. Accept two sources: literature the operator brings in, and mining output.
3. Keep the prompt cost bounded: a run sees the relevant handful, never the
   whole library.

## Non-goals

- Replacing `report.json`. Per-run detail stays there; the artifact store is an
  index over it.
- Storing individual hypotheses. They are the evidence, not the finding.
- Vector search. See "Retrieval" for why tags suffice.

## Concept model

Three layers, deliberately separated by lifetime:

| Layer | Content | Growth | Lives in |
|---|---|---|---|
| Run record | hypotheses, IC, verdicts of one run | unbounded | `report.json` |
| **Research memory** | what a mechanism looks like after N tests | bounded | artifact store |
| Factor | code that survived evaluation | small | factor zoo |

The middle layer is what this document is about. It is also what makes the
system's output improve over time: run 50 is only better than run 1 if run 50
knows what runs 1–49 ruled out.

## Data model

Extend `ResearchArtifactRevision` (see `agent/src/research_artifacts/models.py`)
with four fields. Everything else — immutable revisions, evidence, `data_as_of`,
provenance hashes — already fits.

```python
mechanism_id: str        # dedup key, e.g. "ivol_puzzle"
theme: str               # one of the eleven existing values
tags: tuple[str, ...]    # ("risk_premium", "cross_sectional") — retrieval
source: str              # "literature" | "experiment" | "both"
citation: str | None     # paper, URL, or operator note
```

`mechanism_id` is the pivot. It does double duty: it is the dedup key (one
artifact per mechanism per universe) and the retrieval key (a run asks for the
mechanisms that share its theme).

`Verification_status` gains `inconclusive` alongside `verified` / `refuted`. A
mechanism tested once with IC +0.023 on 91 sessions is not refuted; it is not
established either, and collapsing that into "refuted" would discard the one
piece of information worth keeping.

### What a revision says

`content` is prose about the mechanism, not a dump of one test:

```markdown
# Idiosyncratic volatility puzzle

**Claim.** Stocks with high idiosyncratic volatility earn lower future returns,
because that risk is not compensated.

**Reference.** Ang, Hodrick, Xing, Zhang (2006).

## What was tested on csi300

- 20-day IVOL vs market, 5-day horizon — IC -0.0345 over 88 sessions
- 60-day IVOL, same horizon — IC -0.0114 over 74 sessions

## Conclusion

Refuted on this universe at this horizon. Both windows agree in sign and
magnitude, so this is not a window-selection failure.
```

The per-test numbers live in `evidence`; the prose says what they mean
together. A reader — human or model — needs the second part, and it is the part
that only exists after summarisation.

## Two sources

### Literature

The operator reads a paper or a post and wants the claim tested locally.
Nothing in the system supports this today; it is the larger of the two gaps.

Minimal entry point:

```
vibe-trading research propose \
  --theme volatility \
  --claim "high idiosyncratic volatility predicts lower returns" \
  --reference "Ang et al. 2006" \
  --universe csi300
```

This writes an artifact with `source="literature"` and `verification_status=
"unverified"`, then optionally runs one mining round against it. When the run
finishes, the artifact gains a revision carrying the measured result.

The distinction matters for trust: a claim from a 2006 paper tested on 2024–2026
A-share data may well be refuted **locally while remaining valid in its original
setting**, and the record should say which one it is contradicting.

### Experiment

Already implemented (`agent/src/factor_mining/artifacts.py`), at the wrong
granularity. Instead of one artifact per hypothesis it must:

1. Take the round's candidates.
2. Map each to a `mechanism_id` (see below).
3. Group by `mechanism_id`.
4. Write **one revision per mechanism**, aggregating that mechanism's candidates.

### Mapping hypotheses to mechanisms

Doing this at read time would mean an LLM call per propose; doing it at write
time costs one call per round and the result is stored once. Write time wins.

Two rules:

- The model picks from the mechanism library supplied in its prompt. It may not
  invent ids; a free-form id defeats deduplication immediately.
- If nothing fits, it emits `mechanism_id = "unclassified"` with a proposed
  name. Those are reviewed and either merged into an existing mechanism or
  promoted to a new entry. The library grows by deliberate decision, not by
  drift.

## Retrieval

A run must see the relevant handful. Three filters, cheapest first:

```python
# 1. Coarse: same theme, same universe. 11 values, no cost.
rows = store.search(theme=current_theme, universe=universe, limit=50)

# 2. Rank: tag overlap, then refuted-before-untested.
scored = sorted(rows, key=lambda r: (
    -len(set(r.tags) & set(current_tags)),
    0 if r.verification_status == "refuted" else 1,
))
selected = scored[:5]
```

Tags rather than embeddings because the corpus is small and hand-curated: with
~60 mechanisms, a tag intersection is as good as a nearest neighbour and costs
nothing per call. Embeddings become worth their complexity past a few thousand
entries, which this design exists to prevent.

### Prompt budget

Rendered as lines, not paragraphs:

```
Mechanisms already tested on csi300 (do not repeat):
- ivol_puzzle [refuted] idiosyncratic volatility, IC -0.0345 over 88 sessions
- range_vs_close_vol [refuted] intraday range vs close variance, IC -0.0039
- semidev_asymmetry [inconclusive] downside semi-deviation, IC +0.0232
```

Five lines ≈ 60 tokens. The full library at 20 entries, rendered as prose,
measures over 600. The budget is the reason for the theme filter, the tag
ranking, and the one-line rendering — not an afterthought to them.

## Visible effect

A run that consults memory should say so, otherwise nobody can tell whether it
worked:

```json
"memory_consulted": [
  {"mechanism_id": "ivol_puzzle", "status": "refuted", "ic": -0.0345},
  {"mechanism_id": "range_vs_close_vol", "status": "refuted", "ic": -0.0039}
]
```

Surfaced on the mining page as "excluded 5 known-failed mechanisms" with an
expander. Without it the feature is only a belief.

## Where the current implementation stands

| Piece | State |
|---|---|
| Artifact store, revisions, evidence, provenance | exists |
| `/research-artifacts` page: search, diff, export | exists |
| Mining writes artifacts | done — but one per hypothesis |
| Mechanism library | **missing** |
| Literature entry point | **missing** |
| Theme/tag retrieval into propose | **missing** |
| 20 existing artifacts | need regrouping into ~8–10 mechanisms |

## Phases

1. **Mechanism library** — one theme's entries as a sample, then the rest. This
   is content work; the schema follows from it.
2. **Data model** — four new fields on the revision, plus `inconclusive`.
3. **Mining write path** — map candidates to mechanisms, one revision per
   mechanism per run.
4. **Retrieval** — theme + tag selection of five, rendered as lines, recorded in
   `memory_consulted`.
5. **Literature entry** — CLI, then a form on the research page.
6. **Regroup the 20 existing artifacts** into mechanism-level series.

Phase 1 blocks everything else and is not a coding task.

## Open questions

**Classification axis.** Theme is proposed as the primary key with theoretical
origin (`risk_premium` / `behavioural` / `microstructure` / `accounting`) as
tags. An alternative is to key on theoretical origin and tag by theme. Theme
keys better for retrieval — a run always starts from one theme — but a mechanism
like "flow pressure" spans several themes and would be split.

**Who writes the library.** Sixty to eighty entries with claims and references
is real research work. Machine-drafted entries need review before they enter,
or the library becomes plausible-sounding text that retrieval then treats as
authoritative.

**Whether literature entries should be auto-verified.** Testing every paper
claim locally on entry costs a run each; testing none means the library fills
with unverified claims that look the same as measured ones. The proposed
default — record as `unverified`, verify on demand — trades library completeness
for cost.

**Universe scoping.** "Refuted on csi300" is not "refuted". Whether a mechanism
should be suppressed across universes once refuted in one is unanswered; the
conservative choice is per-universe records with the universe in the key, at the
cost of a library that grows with each universe added.
