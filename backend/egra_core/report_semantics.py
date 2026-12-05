"""Controlled Chinese report evidence for the current synthetic task."""
import re


TASK_PHRASES = {
    "stair descent": ("下楼梯", "下楼", "下台阶"),
    "stair ascent": ("上楼梯", "上楼", "上台阶"),
    "level walking": ("平地行走", "平地步行", "平地走路", "平地上行走", "平地上步行", "平路行走", "平路步行", "平地走"),
    "sit-to-stand": ("从坐位起立", "从坐位站起", "从坐姿站起", "从坐姿起立", "由坐位起立", "由坐位站起",
                     "从椅子上站起", "从椅子上起身", "坐站转换", "从坐到站", "由坐到站", "坐到站"),
}

LEXICON = (
    ("location", "medial knee contact", ("内侧接触处", "膝内侧", "内侧接触")),
    ("sensation", "pressure", ("压迫", "勒痛", "压痛")),
    *(("activity", task, phrases) for task, phrases in TASK_PHRASES.items()),
    ("factor", "strap pressure", ("绑带勒得太紧", "绑带过紧", "绑带勒紧", "绑带太紧", "绑带压迫",
                                  "束带勒得太紧", "束带过紧", "束带勒紧", "束带太紧", "束带压迫")),
    ("trigger_phase", "weight bearing", ("承重", "负重")),
    ("reported_side", "left", ("左膝", "左侧膝")),
    ("reported_side", "right", ("右膝", "右侧膝")),
    ("reported_side", "ambiguous", ("双膝", "两膝", "双侧膝")),
)

CLAUSE = re.compile(r"[^，,。；;！？!?\n]+[？?]?")
PAST = r"以前|之前|此前|曾经|曾有|上次|上一次|过去|昨天|昨日|以往|原先|当时"
CURRENT = r"现在|目前|本次|这次|此次|今天|今日"
TIME_CHANGE = re.compile(rf"(?P<past>{PAST})|(?P<current>{CURRENT})|(?P<later>之后|以后|后来|随后)")
QUALIFIER = re.compile(r"不(?!适)|没|未|无|否认|并非|可能|似乎|好像|也许|或许|疑似|是否|难以|非\s*$")
UNCERTAIN_SUFFIX = re.compile(r"\s*(?:不确定|不清楚|无法确认|存疑|还是|或是|吗|[？?])")
RESOLVED = re.compile(r"(?:消失|解决|解除|消退|恢复正常|不再|已(?:经)?缓解|好了)")
GENERAL_RESOLUTION = re.compile(
    rf"^(?:(?:{CURRENT})|这些|这个|上述|那种|那些|症状|问题|不适|情况|也|都|已|经|完全|基本)*"
    r"(?:消失|解决|解除|消退|恢复正常|好了)"
)
DESIRED = re.compile(r"希望|想要|为了|避免|防止")
ASYMPTOMATIC_SIDE = re.compile(
    r"\s*盖?(?:的?(?:内侧|外侧))?\s*(?:(?:没有(?:出现)?|并无|未出现|未感到|无)(?:明显)?(?:不适|疼痛|压迫|压痛|勒痛)|不[疼痛])"
)

# A task negative has a closed grammar. Unexplained text (including an
# unsupported second symptom) must never turn absence of a match into a denial.
TASK = "(?:" + "|".join(re.escape(phrase) for phrases in TASK_PHRASES.values() for phrase in phrases) + ")(?:过程中|期间|时)?"
BODY = r"(?:(?P<side>左|右|双|两)(?:侧)?)?膝(?:关节|盖)?(?:内侧(?:接触处)?)?"
SYMPTOM = r"(?:不适|疼痛|疼|痛|压迫感?|压痛|勒痛|麻木)"
DENIAL = re.compile(
    rf"(?:(?:{CURRENT})|{TASK}|{BODY}|我|均|都)*"
    rf"(?:没有|并无|毫无|未|无|否认)(?:出现|感觉到|感受到|感到|感觉)?(?:任何)?"
    rf"{SYMPTOM}(?:(?:和|或|及|、){SYMPTOM})*"
)
NEUTRAL_CONTEXT = re.compile(rf"(?:(?:{CURRENT})|{TASK}|膝关节活动正常|活动正常)+")


def _current_clauses(text):
    """Carry explicit history across clauses until the report returns to now."""
    clauses, past = [], False
    current_start = observation_start = 0
    for chunk in CLAUSE.finditer(text):
        start = chunk.start()
        for change in TIME_CHANGE.finditer(chunk.group()):
            at = chunk.start() + change.start()
            # "压迫是上次佩戴时出现的" qualifies the whole preceding assertion.
            if at > start and not past and change.lastgroup != "past":
                clauses.append((start, text[start:at]))
            start = at
            if change.lastgroup != "later":
                past = change.lastgroup == "past"
            if not past:
                observation_start = at
                if change.lastgroup == "current":
                    current_start = at
        if not past:
            clause = text[start:chunk.end()]
            if GENERAL_RESOLUTION.match(clause.strip()):
                clauses.clear()
            clauses.append((start, clause))
    return clauses, current_start, observation_start


def _denial_spans(text, side, offset):
    """Every clause in the supplied interval must have a known interpretation."""
    spans, normal_function = [], False
    for chunk in CLAUSE.finditer(text, offset):
        start, raw = chunk.start(), chunk.group()
        clause = raw.strip()
        if NEUTRAL_CONTEXT.fullmatch(clause):
            normal_function |= "活动正常" in clause
            continue
        denied = DENIAL.fullmatch(clause)
        if not denied or (denied["side"] in ("左", "右") and {"左": "left", "右": "right"}[denied["side"]] != side):
            return []
        start += raw.index(clause)
        spans.append({"field": "discomfort_report", "text": clause, "start": start, "end": start + len(clause),
                      "evidence_id": f"TXT_NO_DISCOMFORT_{len(spans) + 1}"})
    broad_denial = any("不适" in span["text"] for span in spans)
    supported_pressure_denial = any("压迫" in span["text"] for span in spans)
    return spans if broad_denial or (supported_pressure_denial and normal_function) else []


def _discomfort_report(text, side, current_start):
    # Filtering out historical clauses can hide a second symptom that began
    # in the past and still persists. First account for the complete report.
    spans = _denial_spans(text, side, 0)
    if not spans and current_start:
        current = _denial_spans(text, side, current_start)
        # A current global denial can supersede earlier complaints. Denying
        # pressure alone says nothing about a different earlier symptom.
        if any("不适" in span["text"] for span in current):
            spans = current
    return {"status": "explicitly_denied" if spans else "undetermined", "spans": spans}


def _matches(field, phrases, clauses):
    matches = [(offset, clause, hit) for phrase in phrases for offset, clause in clauses
               for hit in re.finditer(re.escape(phrase), clause)]
    if field in {"sensation", "factor"}:
        # A desire to relieve pressure is not an observation of pressure.
        matches = [entry for entry in matches if not DESIRED.search(entry[1])]
        relevant = [clause for _, clause, _ in matches]
        if field == "factor":
            relevant += [clause for _, clause in clauses if re.search(r"[绑束]带", clause)
                         and re.search(r"紧|勒|压迫|压痛", clause) and not DESIRED.search(clause)]
        if any(QUALIFIER.search(clause) or RESOLVED.search(clause) or clause.endswith(("?", "？"))
               for clause in relevant):
            return []
        return matches
    affirmed = [(offset, clause, hit) for offset, clause, hit in matches
                if not QUALIFIER.search(clause[:hit.start()])
                and not UNCERTAIN_SUFFIX.match(clause[hit.end():])
                and (field != "reported_side" or not ASYMPTOMATIC_SIDE.match(clause[hit.end():]))]
    return affirmed if field == "reported_side" or len(affirmed) == len(matches) else []


def extract_report(text, side, *, legacy_activity=False):
    clauses, current_start, observation_start = _current_clauses(text)
    # Several current tasks leave the measured event's activity unresolved.
    # Historical snapshots used only the stair-descent vocabulary.
    ambiguous_task = not legacy_activity and sum(
        any(phrase in clause for phrase in phrases for _, clause in clauses)
        for phrases in TASK_PHRASES.values()
    ) > 1
    # A new description of the current state supersedes prior symptom claims.
    # Earlier activity and location can still describe the same task.
    current_observations = [clause for clause in clauses if clause[0] >= observation_start]
    result = {field: None for field, _, _ in LEXICON}
    result["discomfort_report"] = ({"status": "undetermined", "spans": []} if ambiguous_task
                                   else _discomfort_report(text, side, current_start))
    result["spans"] = []
    evidence = [{"id": span["evidence_id"], "modality": "text", "description": "Explicit current symptom denial",
                 "value": {"normalized": "explicitly_denied", "span": span}}
                for span in result["discomfort_report"]["spans"]]
    for field, value, phrases in LEXICON:
        if field == "activity" and (ambiguous_task or (legacy_activity and value != "stair descent")):
            continue
        source = current_observations if field in {"sensation", "factor"} else clauses
        matches = _matches(field, phrases, source)
        if not matches:
            continue
        offset, _, hit = matches[0]
        identifier = f"TXT_{field.upper()}"
        if field == "reported_side":
            identifier += f"_{value.upper()}"
        span = {"field": field, "text": hit.group(), "start": offset + hit.start(), "end": offset + hit.end(),
                "evidence_id": identifier}
        result[field] = "ambiguous" if field == "reported_side" and result[field] else value
        result["spans"].append(span)
        evidence.append({"id": identifier, "modality": "text", "description": f"Controlled Chinese lexicon: {field}",
                         "value": {"normalized": value, "span": span}})
    return result, evidence
