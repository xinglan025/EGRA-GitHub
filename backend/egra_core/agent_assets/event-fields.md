# Event evidence dictionary

The event object (`E_i`) binds a measured event interval to observations in this repository's synthetic vocabulary. Version 3 retains extracted text spans when normalization returns unknown, carries facial quality in the reliability state and identifies the selected still by its archived media slot. A task-level negative or an unmeasured interval has no event object.

## Envelope

| Key | Meaning and source |
| --- | --- |
| `schema_version` | Integer `3` for new records. The companion Draft 2020-12 schema also accepts versions 1 and 2. |
| `case_id`, `source_kind` | Values from the current case. This schema describes the `synthetic` profile. |
| `boundary` | `start_s` and `end_s` are seconds on the current recording clock. The measured interval includes its start and excludes its end. `evidence_ids` links to `EMG_WINDOW`. |
| `raw_text` | The complete original report, with its punctuation and spacing. Use this string when resolving text offsets. |
| `fields` | The five event fields listed below. Each contains a normalized `value` and its `evidence_ids`. |
| `observations` | A dictionary keyed by local evidence ID. Resolve IDs within this event. The same ID in a different case can refer to different observations. |
| `reliability` | Cross-modal agreement, the Equation 9 risk flag, and the wider operational review status. |
| `context` | The declared task, configuration and wearing side, together with textual activity and reported side. The workflow retrieves participant priors and engineering limits separately. |

## Five event fields

| Field | Interpretation | Current evidence |
| --- | --- | --- |
| `location` | Normalized contact region, such as `medial knee contact`. | The location phrase in the report, typically `TXT_LOCATION`. |
| `sensation` | Reported quality of discomfort, such as `pressure`. | The current, affirmed sensation phrase, typically `TXT_SENSATION`. |
| `severity` | Physiological class from the localized window, one of `none`, `mild`, `moderate`, `severe`. | `EMG_SEVERITY` carries the score and confidence. Class `none` in a measured window triggers review. |
| `trigger_phase` | A reported subphase, such as `weight bearing`. | A literal phase span and `EMG_WINDOW`, with `context_refs = ["context.task", "boundary"]`. |
| `contributing_factor` | A reported wearing factor, such as `strap pressure`. | The literal `factor` span, typically `TXT_FACTOR`, with `context_refs = ["context.configuration"]`. |

The published method uses field-specific admissible values and similarity thresholds. The synthetic extractor has a narrower Chinese vocabulary, with the normalized values shown above. An unmapped field retains `value = null` and empty references. If extraction produced a literal span, its quote, field and offsets remain in `observations`. The full original description is preserved verbatim.

## Observation records

| Record | Fields and units |
| --- | --- |
| `TXT_*` | `modality = "text"`. `field` identifies the source slot. `quote` is the verbatim text at the half-open interval `[start, end)` in `raw_text`. Offsets count Unicode code points from zero. In JavaScript use `Array.from(raw_text).slice(start, end).join("")`. `normalized` is included when present in the source record. |
| `EMG_WINDOW` | `modality = "physiology"`. `start_s` and `end_s` must match the envelope boundary. The optional `method` identifies the localizer actually used. |
| `EMG_SEVERITY` | `severity`, ordinal `level` (0–3 in v2) and `confidence` (0–1) describe the selected class. Optional `baseline_rms` and `active_rms` are in synthetic signal units, and `log_rms_contrast` is their natural-log ratio. Optional `method` and `class_probabilities` preserve the classifier output. |
| `FACE_PSPI` | `pspi` is the maximum score (0–16) among eligible AU samples inside the event. Equal maxima select the earliest eligible sample in this replay. `quality` is that sample's tracking confidence (0.8–1) and `time_s` its task timestamp. The paper's integer bands are 0, 1–2, 3–5 and 6–16. Continuous synthetic scores use 0, (0,2], (2,5] and (5,16]. |

`FACE_PSPI.representative_frame` identifies a schematic still aligned to the selected AU sample. Resolve `media_slot` at `GET /api/runs/{run_id}/media/{media_slot}`. Version 3 uses `face` and version 2 uses the compatible alias `frame`. Both routes verify the recorded timestamp and content digest. The descriptor includes `kind = "synthetic_schematic"` and the still's `time_s`. If only the timed AU sample exists, the frame reference is null and the sample measurements remain available. Samples with missing intensities or invalid tracking confidence are ineligible. If no sample qualifies, the measured event retains `available = false` and null facial measurements. If no facial observation record was supplied, `FACE_PSPI` is null.

## Reliability and task context

| Key | Interpretation |
| --- | --- |
| `reliability.consistency` | `supported` if physiological and available facial levels differ by at most one. Missing facial evidence yields `undetermined`. A recorded `conflict` is grounds for recovery in the current workflow. |
| `reliability.facial_quality` | The selected facial sample's tracking confidence, copied from `observations.FACE_PSPI.quality` and checked against it. A missing sample gives `null`. This is the quality component of the reliability state in Eq. (10), present from v3. |
| `reliability.risk`, `reliability.paper_risk` | From v2 both represent Equation 9. Risk is true when confidence is strictly below the recorded threshold or the two modalities conflict. A missing face with sufficient sEMG confidence has `undetermined` consistency and `risk = false`. In v1, `risk` denotes the wider review flag and `paper_risk` is optional. |
| `reliability.physiology_confidence_threshold` | The local synthetic classifier uses 0.60. The paper determines thresholds on its validation folds. |
| `reliability.review_required`, `reliability.reasons` | The operational review flag and recorded qualifications. Review also covers missing facial evidence, unknown evidence needed for the engineering rules, and conflicts with task context. |
| `context.task`, `context.configuration`, `context.side` | Recorded task, product configuration and wearing side. |
| `context.activity` | Normalized activity and its evidence IDs. Activity links the literal span to the measured window. Unknown or conflicting activity is preserved for review. |
| `context.reported_side` | Side explicitly stated in the report and its text references. A bilateral phrase or separate left and right observations yield `ambiguous` and request review. It can be unknown even when the wearing side is known. |

## Manuscript and replay methods

Page numbers below count the PDF cover pages. The printed article page number is two lower.

| Manuscript | Implementation and coverage |
| --- | --- |
| §3.1, PDF pp. 8–10. Tables A1–A3, PDF pp. 31–32. | The candidate-grid mode uses full 1.0-s windows at 0.5-s stride that overlap the clipped anchor expanded by 1.0 s per side. It ranks measured medial-channel RMS relative to a within-task baseline. Historical sustained-RMS replays can have longer intervals. The research used four muscle channels, a separate approximately 30-s pre-task calibration, fold-specific scaling and learned Attention-MIL weights. These recordings, weights and fold assignments are absent from the demo. |
| §3.2.1, PDF p. 11. Table 5, PDF p. 17. Tables A2, A4 and A5, PDF pp. 31–32. | The demo classifies synthetic RMS contrast against independent synthetic references, selects the highest qualified synthetic AU-derived PSPI in the unshifted window, and extracts literal spans with a controlled Chinese dictionary. The research used trained TS2Vec with temperature 1.59, OpenFace 2.2.0, RoBERTa-CRF and BGE-M3 with validation-fold thresholds. The published component metrics apply to the research data and models. |
| §3.2.2, PDF pp. 11–12. Equations 7–10 and Table 4. | Version 3 records the five normalized fields, text spans, evidence bindings, task context, physiological class and confidence, selected facial sample and available still, and the three reliability components. The same recorded confidence threshold governs risk and the synthetic workflow's admission check. |

In §3.1.1, training segments with a reported NPRS of zero form negative bags without a peak-experience anchor. The synthetic replay has no independently collected NPRS labels. An absent anchor leaves the event unlocalized. Its supported task-level negatives require measured low activation across the task and a current explicit denial in the report.

## Python interface

```python
from egra_core.evidence import build_event_package
from egra_core.evidence_contract import build_evidence_contract, validate_evidence_contract

package = build_event_package(case, analysis)
event = build_evidence_contract(case, analysis, package)
validate_evidence_contract(event)
```

Archive validation passes the recorded schema version to reconstruct earlier events. The builder checks measurement bindings. The validator checks finite JSON values, source references, literal offsets, event timing, PSPI bands and the reliability calculation. Structural errors raise `EvidenceContractError`, a subclass of `ValueError`.
