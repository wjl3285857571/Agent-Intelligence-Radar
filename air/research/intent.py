"""A1: turn a natural-language research request into an explicit, inspectable intent.

The host model can call this (or supersede it) to record what the user asked
for, what was only inferred, which dimensions and sources matter, and which
question (if any) is worth asking before spending retrieval budget.  The CLI
without a host still gets a checkable initial plan from the same function.

Nothing here hardcodes a whole question or a platform bundle: every field is
derived from the wording of the request, an optional background note and any
explicit CLI limits.
"""

import re


RESEARCH_TYPES = ("pain_points", "projects", "methods", "general")

_PAIN_TERMS = (
    "痛点", "抱怨", "吐槽", "槽点", "踩坑", "问题最多", "讨论最多", "最常遇到",
    "pain point", "pain points", "complaints", "frustrations", "struggles",
    "most discussed", "burning issues",
)
_PROJECT_TERMS = (
    "项目", "仓库", "开源", "工具推荐", "框架推荐", "库推荐", "插件推荐", "方案推荐",
    "工具", "软件",
    "repo", "repos", "repository", "repositories", "open source", "open-source",
    "project", "projects", "library", "libraries", "toolkit", "framework",
)
_METHOD_TERMS = (
    "怎么", "如何", "怎样", "方法", "技巧", "指南", "教程", "入门", "最佳实践",
    "流程", "步骤", "怎么写", "怎样写", "如何写", "怎么写好", "写好",
    "how to", "how do", "how can", "best practice", "best practices", "guide",
    "tutorial", "tips", "techniques", "method", "methods", "workflow",
)

_CODING_CONTEXT_TERMS = (
    "编程", "代码", "开发", "调试", "函数", "接口", "脚本", "算法", "前端", "后端",
    "数据库", "重构", "单元测试", "报错", "编程任务", "写代码", "改代码", "code",
    "coding", "programming", "developer", "debug", "refactor", "function", "sql",
    "api", "script", "unit test", "pull request", "repository", "软件工程",
)
_WRITING_CONTEXT_TERMS = (
    "写作", "文案", "文章", "小说", "剧本", "公众号", "邮件", "营销", "翻译", "润色",
    "标题", "诗歌", "标书", "简历", "writing", "copywriting", "essay", "blog",
    "novel", "screenplay", "email", "marketing copy", "translation", "proofreading",
)

_SUPPORTED_SOURCES = ("github", "x", "reddit", "douyin", "hackernews", "arxiv")

_SOURCE_PATTERNS = {
    "github": re.compile(r"github|开源仓库|代码仓库", re.IGNORECASE),
    "x": re.compile(r"twitter|推特|(?<![A-Za-z0-9])[Xx](?![A-Za-z0-9])"),
    "reddit": re.compile(r"reddit", re.IGNORECASE),
}

_CN_DIGITS = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7,
              "八": 8, "九": 9, "十": 10}

_TIME_PATTERNS = (
    re.compile(r"(?:最近|近|过去)\s*(\d+)\s*(?:天|日)"),
    re.compile(r"(?:最近|近|过去)\s*([一二两三四五六七八九十]+)\s*(?:天|日)"),
    re.compile(r"(?:last|past|recent)\s+(\d+)\s+days?", re.IGNORECASE),
    re.compile(r"(?:最近|近)\s*一周|past\s+week|last\s+week", re.IGNORECASE),
    re.compile(r"(?:最近|近)\s*(?:一个月|一月)|past\s+month|last\s+month", re.IGNORECASE),
)

_EXCLUSION_RE = re.compile(
    r"(?:不要|排除|不包括|不含|除此之外|除了)\s*([A-Za-z0-9\u4e00-\u9fff/+._-]+)")
_LANGUAGE_EXPLICIT_RE = re.compile(
    r"(?:用|以|仅限|只要|需要)\s*(中文|英文|英语|日文|日语|简体中文|繁体中文|chinese|english|japanese)"
    r"|(?:in|only)\s+(chinese|english|japanese)", re.IGNORECASE)

_LANGUAGE_NAMES = {
    "中文": "zh", "简体中文": "zh", "chinese": "zh", "繁体中文": "zh-Hant",
    "英文": "en", "英语": "en", "english": "en", "日文": "ja", "日语": "ja", "japanese": "ja",
}


def normalize_search_terms(value):
    """Normalise explicitly public search terms; never parse ``--background``.

    The field is deliberately separate from private background context.  It
    accepts a string (comma/Chinese-comma/顿号/newline separated) or a list of
    such strings.  Marker-like prefixes and narrative punctuation are rejected
    so a pasted background paragraph cannot silently become public input.
    """
    raw_items = []
    if isinstance(value, (list, tuple)):
        raw_items.extend(value)
    elif value is not None:
        raw_items.append(value)
    terms = []
    for raw in raw_items:
        for piece in re.split(r"[,，、\n\r]+", str(raw or "")):
            segment = piece.strip().strip("`*").strip().strip("\"'“”‘’「」")
            if not segment:
                continue
            if re.search(r"[:：。！？!?；;]", segment):
                raise ValueError(
                    "--search-terms accepts bare public terms only; do not include a "
                    "marker suffix or narrative punctuation"
                )
            if len(segment) > 60 or len(segment.split()) > 6:
                raise ValueError("--search-terms entries must be short public phrases")
            lowered = " ".join(segment.split()).lower()
            if lowered not in terms:
                terms.append(lowered)
    if len(terms) > 8:
        raise ValueError("--search-terms accepts at most 8 public search terms")
    return terms


def _contains_any(text, terms):
    lowered = str(text or "").lower()
    hits = []
    for term in terms:
        if term.isascii():
            if re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", lowered):
                hits.append(term)
        elif term in lowered:
            hits.append(term)
    return hits


def detect_research_type(query, background=None):
    """Classify the *kind of answer* the user wants, with the matched terms."""
    text = f"{query or ''} {background or ''}"
    scores = {
        "pain_points": _contains_any(query, _PAIN_TERMS),
        "projects": _contains_any(query, _PROJECT_TERMS),
        "methods": _contains_any(query, _METHOD_TERMS),
    }
    # Explicit intent words in the question outrank soft background hints.
    order = ("pain_points", "projects", "methods")
    best = max(order, key=lambda name: (len(scores[name]), -order.index(name)))
    if scores[best]:
        return best, scores[best]
    return "general", []


def detect_scene(query, background=None):
    """Return (scene, source, evidence) for the task scene.

    Without background we never lock the request to coding.  An explicit
    writing restriction in the question itself (e.g. 文案/写作) is recorded as
    ``explicit_query``; a coding background note yields ``coding`` marked as
    ``background_inferred`` so the host can show it is an inference.
    """
    query_writing = _contains_any(query, _WRITING_CONTEXT_TERMS)
    query_coding = _contains_any(query, _CODING_CONTEXT_TERMS)
    if query_writing:
        return "writing", "explicit_query", {"matched": query_writing}
    if background:
        bg_writing = _contains_any(background, _WRITING_CONTEXT_TERMS)
        bg_coding = _contains_any(background, _CODING_CONTEXT_TERMS)
        if bg_coding and not bg_writing:
            return "coding", "background_inferred", {"matched": bg_coding, "background": background}
        if bg_writing and not bg_coding:
            return "writing", "background_inferred", {"matched": bg_writing, "background": background}
        if bg_coding and bg_writing:
            if query_coding and not query_writing:
                return "coding", "background_inferred", {"matched": bg_coding, "background": background}
            if query_writing and not query_coding:
                return "writing", "background_inferred", {"matched": bg_writing, "background": background}
            # Both present in the background and nothing in the query: do not
            # silently pick one; stay general and expose both as open questions.
            return "general", "ambiguous_background", {"matched": bg_coding + bg_writing}
    if query_coding:
        return "coding", "query_hint", {"matched": query_coding}
    return "general", "default_general", {"matched": []}


def detect_language(query, explicit=None):
    if explicit:
        return str(explicit), "explicit_parameter"
    match = _LANGUAGE_EXPLICIT_RE.search(query or "")
    if match:
        token = match.group(1) or match.group(2)
        return _LANGUAGE_NAMES.get(token.lower(), token.lower()), "explicit_query"
    if re.search(r"[\u4e00-\u9fff]", query or ""):
        return "zh", "inferred_query_script"
    return "en", "inferred_query_script"


def _cn_number(text):
    if text == "十":
        return 10
    if text.startswith("十"):
        return 10 + _CN_DIGITS.get(text[1:], 0)
    if "十" in text:
        left, _, right = text.partition("十")
        return _CN_DIGITS.get(left, 1) * 10 + (_CN_DIGITS.get(right, 0) if right else 0)
    value = 0
    for ch in text:
        value = value * 10 + _CN_DIGITS.get(ch, 0)
    return value


def detect_time(query, explicit_days=None):
    if explicit_days is not None:
        if type(explicit_days) is not int or explicit_days <= 0:
            raise ValueError("days must be a positive integer")
        return explicit_days, "explicit_parameter"
    text = query or ""
    for pattern in _TIME_PATTERNS:
        match = pattern.search(text)
        if match:
            if match.lastindex:
                raw_value = match.group(1)
                if raw_value.isdigit():
                    days = int(raw_value)
                else:
                    days = _cn_number(raw_value)
            else:
                days = 7 if re.search(r"week|一周", match.group(0)) else 30
            return days, "explicit_query"
    return None, "not_specified"


def detect_exclusions(query):
    found = []
    for match in _EXCLUSION_RE.finditer(query or ""):
        token = match.group(1).strip("，,。.；;：:")
        if token and token not in found:
            found.append(token)
    return found


def detect_requested_sources(query, explicit_sources=None):
    if explicit_sources:
        cleaned = [s.strip().lower() for s in explicit_sources if s and s.strip()]
        bad = [s for s in cleaned if s not in _SUPPORTED_SOURCES]
        if bad:
            raise ValueError("unsupported research source(s): " + ", ".join(bad))
        return [p for p in _SUPPORTED_SOURCES if p in cleaned], "explicit_parameter"
    found = [p for p in ("github", "x", "reddit") if _SOURCE_PATTERNS[p].search(query or "")]
    if found:
        return found, "explicit_query"
    return None, "not_specified"


def _dimensions_for(research_type, scene):
    if research_type == "pain_points":
        return [
            {"name": "workflow_blockers", "question": "工作流里卡在哪里、触发条件是什么"},
            {"name": "frequency_and_spread", "question": "有多少独立讨论串提到，分布在哪些平台"},
            {"name": "workarounds", "question": "用户现在怎么绕过或缓解"},
            {"name": "counterexamples", "question": "有没有相反体验或明确反例"},
        ]
    if research_type == "projects":
        dims = [
            {"name": "mechanism", "question": "它用什么机制实现目标能力"},
            {"name": "implementation_evidence", "question": "仓库、文档、发布说明或必要代码能否证明实现"},
            {"name": "maintenance", "question": "最近提交、发布与维护状态"},
            {"name": "adoption_and_feedback", "question": "真实使用反馈、已知问题与替代方案"},
            {"name": "limitations", "question": "适用条件、局限与未核实点"},
        ]
        return dims
    if research_type == "methods":
        dims = [
            {"name": "task_scenarios", "question": f"哪些任务场景适用（当前侧重：{scene}）"},
            {"name": "method_patterns", "question": "可复用的方法与结构"},
            {"name": "before_after_examples", "question": "改写前/改写后示例与解释"},
            {"name": "applicability", "question": "适用条件与边界"},
            {"name": "counterexamples", "question": "失效案例或反例"},
        ]
        return dims
    return [
        {"name": "overview", "question": "主题的整体情况与关键事实"},
        {"name": "evidence", "question": "有哪些可追溯的一手依据"},
        {"name": "counterexamples", "question": "有哪些反例、争议或不同解释"},
    ]


def _necessary_sources(research_type, requested):
    if research_type == "pain_points":
        base = list(requested or _SUPPORTED_SOURCES)
        return {"primary": base, "supporting": [], "note": "每个指定平台都要有窗内独立讨论与评论状态"}
    if research_type == "projects":
        return {"primary": ["github"], "supporting": ["project_docs", "release_notes", "x", "reddit"],
                "note": "仓库与实现依据为主；社媒只用于发现名称/别名/原帖线索，再回查仓库"}
    if research_type == "methods":
        return {"primary": ["official_guides", "practitioner_examples"],
                "supporting": list(requested or ["github", "x", "reddit"]),
                "note": "优先一手指南与可复查实践；社区讨论用于场景、反例和边界"}
    return {"primary": list(requested or _SUPPORTED_SOURCES), "supporting": [],
            "note": "按问题补充必要来源"}


def _evidence_standard(research_type):
    if research_type == "pain_points":
        return ("按独立讨论串计数并分平台列出；原文与评论须在窗内；反例单列；"
                "不跨平台累加点赞/评分；不用仓库更新时间代替讨论时间。")
    if research_type == "projects":
        return ("每个推荐都要指向仓库和实现依据（README/目录/发布说明/必要代码）；"
                "按机制比较；星标只作辅助不作门槛；不运行陌生仓库；"
                "同名歧义、仅转载或找不到原项目要标待核实。")
    if research_type == "methods":
        return ("按任务场景梳理方法、示例、适用条件与反例；优先一手指南和可复查实践；"
                "自拟示例要明确标注；没有对比实验不声称提升幅度。")
    return "主张须绑定原文、引文与时间；区分来源陈述、反例与综合判断。"


def _open_questions(research_type, scene, background):
    questions = []
    if research_type == "methods" and not background and scene == "general":
        questions.append("用户的具体任务场景是什么（编程、写作、学习、日常工作等）？")
        questions.append("是否已有在用的模型或工具，以及希望优化的指标？")
    elif research_type == "projects":
        questions.append("偏向可直接使用的工具，还是可借鉴机制的研究原型？")
        questions.append("是否有语言、许可证、部署方式或维护活跃度上的硬限制？")
    elif research_type == "pain_points":
        questions.append("关注哪些产品或子领域，是否需要区分个人体验与团队流程？")
    else:
        questions.append("用户更关心结论、证据还是可执行步骤？")
    if scene == "coding":
        questions.append("编程场景是否集中在特定语言、框架或 IDE？")
    return questions


_FOLLOWUP_HISTORY_RE = re.compile(
    r"(?:上次|上一次|之前(?:那)?(?:几个|些|批)?项目).{0,12}(?:更新|变化|改了|新增|变了|有什么新|进展)"
    r"|(?:那几个项目|上次那些|上次的).{0,8}(?:更新|变化|怎么样|如何)"
    r"|what\s+changed.{0,20}(?:last|previous)\s+(?:time|run|projects?)", re.IGNORECASE)
_FRESH_RESEARCH_RE = re.compile(
    r"重新(?:全面)?(?:调研|搜索|查|研究|盘点)|从头(?:调研|搜|来)|全面重做|全部重搜|重新搜一遍|"
    r"start\s+over|fresh\s+(?:full\s+)?research|research\s+again\s+from\s+scratch", re.IGNORECASE)
_DIRECT_REPO_RE = (
    re.compile(r"https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)"),
    re.compile(r"(?:repo|仓库|项目地址|项目仓库)\s*[:：]?\s*([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)", re.IGNORECASE),
    re.compile(r"(?:查一下|看看|了解|调研)\s*([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)"),
)


def detect_history_mode(query):
    text = str(query or "")
    if _FRESH_RESEARCH_RE.search(text):
        return "fresh_full"
    if _FOLLOWUP_HISTORY_RE.search(text):
        return "followup"
    return "normal"


def detect_direct_repo(query):
    text = str(query or "")
    for regex in _DIRECT_REPO_RE:
        match = regex.search(text)
        if match:
            if regex.groups >= 2:
                owner, name = match.group(1), match.group(2).removesuffix(".git")
            else:
                owner, _, name = match.group(1).partition("/")
                name = name.removesuffix(".git")
            if owner and name and owner.lower() not in ("search", "topics", "orgs", "users"):
                return f"{owner}/{name}"
    return None


def decompose_intent(query, *, background=None, sources=None, days=None, language=None,
                     exclusions=None, depth=None, search_terms=None):
    """Return the A1 intent bundle for ``query`` with optional context/limits."""
    raw = str(query or "").strip()
    if not raw:
        raise ValueError("research query must be non-empty")
    research_type, type_hits = detect_research_type(raw, background)
    direct_repo = detect_direct_repo(raw)
    if direct_repo and research_type != "methods":
        research_type = "projects"
    scene, scene_source, scene_evidence = detect_scene(raw, background)
    requested, sources_source = detect_requested_sources(raw, sources)
    detected_days, days_source = detect_time(raw, days)
    lang, lang_source = detect_language(raw, language)
    public_terms = normalize_search_terms(search_terms)
    excl = [str(item).strip() for item in (exclusions or []) if str(item).strip()]
    for item in detect_exclusions(raw):
        if item not in excl:
            excl.append(item)

    # Exclusions remove platforms from the effective list but stay recorded.
    removed = []
    if requested:
        kept = []
        for platform in requested:
            if any(platform.lower() in item.lower() or item.lower() in platform.lower() for item in excl):
                removed.append(platform)
            else:
                kept.append(platform)
        requested = kept or requested

    effective_days = detected_days
    days_inferred = None
    if days_source == "not_specified":
        if research_type == "pain_points":
            effective_days, days_inferred = 7, "default_window_for_pain_points"
        else:
            effective_days, days_inferred = None, "open_ended_until_user_specifies"

    dimensions = _dimensions_for(research_type, scene)
    necessary = _necessary_sources(research_type, requested)
    open_questions = _open_questions(research_type, scene, background)

    clarification = {"needed": False, "question": None}
    if research_type in ("general", "methods") and not background and scene == "general":
        topics = re.sub(r"[？?。.!！\s]+", "", raw)
        if len(topics) <= 12 and research_type == "general":
            clarification = {
                "needed": True,
                "question": f"你说的「{topics}」更偏哪类场景（编程、写作、学习或日常工作）？先按通用场景低成本探索，也可以随时补充。",
            }

    intent = {
        "schema": "air.research.intent.v1",
        "goal": _goal_text(research_type, raw),
        "research_type": research_type,
        "research_type_matches": type_hits,
        "scene": scene,
        "scene_source": scene_source,
        "scene_evidence": scene_evidence,
        "background_provided": bool(background),
        "explicit": {
            "sources": requested if sources_source in ("explicit_parameter", "explicit_query") else [],
            "days": detected_days if days_source in ("explicit_parameter", "explicit_query") else None,
            "language": lang if lang_source != "inferred_query_script" else None,
            "exclusions": excl,
            "scene": scene if scene_source == "explicit_query" else None,
            "search_terms": public_terms,
        },
        "inferred": {
            "sources": requested if sources_source == "not_specified" else [],
            "sources_source": sources_source,
            "days": days_inferred and effective_days,
            "days_source": days_inferred or days_source,
            "language": lang if lang_source == "inferred_query_script" else None,
            "scene": scene if scene_source in ("background_inferred", "query_hint", "default_general") else None,
            "depth": depth or "standard",
        },
        "dimensions": dimensions,
        "necessary_sources": necessary,
        "open_questions": open_questions,
        "evidence_standard": _evidence_standard(research_type),
        "clarification": clarification,
        "exclusion_effects": {"removed_platforms": removed},
        "history_mode": detect_history_mode(raw),
        "direct_repo": direct_repo,
        "background": background or None,
    }
    return intent


def _goal_text(research_type, raw):
    if research_type == "pain_points":
        return "找出该主题下讨论最集中的痛点，并按独立讨论串给出可追溯的样本内排名"
    if research_type == "projects":
        return "找出符合主题的开源项目，按实现机制比较并核实每个推荐的证据"
    if research_type == "methods":
        return "整理可照做的方法、示例、适用条件与反例，并给出依据和边界"
    return "回答用户问题并给出可追溯的依据、范围与缺口"
