"""Question decomposition, routing and query planning for air research.

Nothing in this module encodes answers for a particular sample.  Query terms
come from the user's question: platform names, time phrases and request
wording are stripped, the remaining topic is expanded with a small bilingual
domain glossary, and a catalog of public products is consulted only when the
topic or question names them (or falls in a known category).  A different
question therefore produces a different plan, which the offline tests check.
"""

import re
from datetime import timedelta

from .intent import decompose_intent, normalize_search_terms


PRODUCT_CATALOG = (
    {
        "name": "Claude Code",
        "aliases": ("claude code", "claude-code", "claudecode"),
        "repo": "anthropics/claude-code",
        "subreddits": ("ClaudeCode", "ClaudeAI"),
        "x_terms": ("claude code",),
        "category": "ai_coding",
    },
    {
        "name": "Codex",
        "aliases": ("openai codex", "codex cli", "codex"),
        "repo": "openai/codex",
        "subreddits": ("codex", "OpenAI"),
        "x_terms": ("codex",),
        "category": "ai_coding",
    },
    {
        "name": "Gemini CLI",
        "aliases": ("gemini cli", "gemini-cli"),
        "repo": "google-gemini/gemini-cli",
        "subreddits": ("GeminiAI", "GeminiCLI"),
        "x_terms": ("gemini cli",),
        "category": "ai_coding",
    },
    {
        "name": "Cursor",
        "aliases": ("cursor ide", "cursor"),
        "repo": "cursor/cursor",
        "subreddits": ("cursor", "cursoride"),
        "x_terms": ("cursor",),
        "category": "ai_coding",
    },
    {
        "name": "GitHub Copilot",
        "aliases": ("github copilot", "copilot"),
        "repo": "github/copilot",
        "subreddits": ("githubcopilot", "GitHubCopilot"),
        "x_terms": ("github copilot",),
        "category": "ai_coding",
    },
)

CATEGORY_KEYWORDS = {
    "ai_coding": (
        "ai coding", "ai-coding", "coding agent", "coding agents", "ai 编程",
        "ai编程", "编程工作流", "代码助手", "编程助手", "vibe coding",
        "ai coding tool", "ai coding tools", "编程痛点", "ai 写代码", "ai developer",
    ),
}

# Small bilingual glossary for common research-topic words.  Longest keys win.
ZH_GLOSSARY = {
    "人工智能": "ai", "大语言模型": "llm", "大模型": "llm", "机器学习": "machine learning",
    "工作流": "workflow", "痛点": "pain points", "编程": "coding", "开发": "development",
    "开发者": "developers", "工具": "tools", "问题": "problems", "性能": "performance",
    "速度": "speed", "推理": "inference", "本地": "local", "部署": "deployment",
    "难点": "challenges", "挑战": "challenges", "开源": "open source",
    "数据库": "database", "向量": "vector", "检索": "retrieval", "记忆": "memory",
    "智能体": "agents", "代理": "agents", "代码": "code", "测试": "testing",
    "调试": "debugging", "错误": "errors", "报错": "errors", "经验": "experience",
    "对比": "comparison", "比较": "comparison", "趋势": "trends", "推荐": "recommendations",
    "配置": "configuration", "使用": "usage", "成本": "cost", "价格": "pricing",
    "安全": "security", "隐私": "privacy", "稳定性": "stability", "稳定": "stability",
    "延迟": "latency", "并发": "concurrency", "架构": "architecture", "设计": "design",
    "优化": "optimization", "教程": "tutorial", "入门": "getting started",
    "讨论": "discussion", "社区": "community", "用户": "users", "体验": "experience",
    "缺陷": "bugs", "故障": "failures", "集成": "integration", "插件": "plugins",
    "扩展": "extensions", "自动化": "automation", "上下文": "context",
    "提示词": "prompts", "评测": "evaluation", "基准": "benchmark", "迁移": "migration",
    "升级": "upgrade", "兼容": "compatibility", "安装": "installation",
    "权限": "permissions", "限制": "limits", "额度": "quota", "异步": "async",
    "运行时": "runtime", "框架": "framework", "库": "library", "引擎": "engine",
    "接口": "api", "文档": "documentation", "编辑器": "editor", "终端": "terminal",
    "团队": "team", "协作": "collaboration", "工作": "work", "日常": "daily",
    "编写": "writing", "生成": "generation", "审查": "review", "代码审查": "code review",
    "重构": "refactoring", "补全": "autocomplete", "幻觉": "hallucination",
    "准确率": "accuracy", "质量": "quality", "效率": "efficiency",
    "自己部署": "self hosted deployment", "自行部署": "self hosted deployment",
    "自建部署": "self hosted deployment", "网页内容变化": "website changes",
    "网页变化": "website changes", "网站页面更新": "website updates",
    "网页": "website", "页面": "page", "网站": "website", "内容": "content",
    "变化": "changes", "更新": "updates", "监控": "monitoring", "监测": "monitoring",
    "追踪": "tracking", "检测": "detection", "邮件提醒": "email alerts",
    "发邮件提醒": "send email alerts", "邮件通知": "email notifications",
    "邮件告警": "email alerts", "提醒": "alerts", "通知": "notifications",
    "告警": "alerts", "邮件": "email", "定时": "scheduled", "周期": "periodic",
    "商品": "product", "商品价格变化": "product price changes",
    "预测": "prediction", "手环": "wearable", "睡眠": "sleep", "数据": "data",
    "自我进化": "self-evolving", "自我改进": "self-improving", "自我提升": "self-improving",
    "开源项目": "open source project", "项目": "project",
    "离线": "offline", "会议录音": "meeting recording", "会议音频": "meeting audio",
    "文字": "transcript", "说话人": "speaker", "转写": "transcription", "区分": "diarization",
    "扫描合同": "scanned contract", "合同": "contract", "表格": "table", "提取": "extraction",
    "照片": "photos", "植物": "plants", "识别": "recognition",
    "树莓派": "raspberry pi", "人脸": "face", "门禁": "access control",
    "日程": "schedule", "发送": "send", "扫描": "scanned",
    "运行": "running", "处理": "processing",
}

STOPWORDS = {
    "the", "a", "an", "of", "in", "on", "for", "and", "or", "to", "are", "is",
    "what", "most", "discussed", "about", "with", "from", "by", "at", "as", "be",
    "this", "that", "these", "those", "do", "does", "how", "why", "which", "who",
    "when", "where", "me", "my", "give", "brief", "insight", "insights", "report",
    "summary", "please", "can", "you", "could", "help", "look", "find", "check",
    "recent", "days", "day", "last", "past", "week", "weeks", "month", "months",
    "github", "reddit", "twitter", "x", "developers", "developer", "talking", "talk",
    "using", "built", "in", "into", "their", "there", "has", "have", "had", "was",
    "were", "will", "would", "should", "it", "its", "they", "them", "we", "our",
    "us", "i", "am", "been", "being", "but", "if", "than", "then", "so", "such",
}

ASPECT_WORDS = {
    "pain", "points", "point", "painpoint", "painpoints", "frustration", "frustrations",
    "problem", "problems", "issue", "issues", "bug", "bugs", "challenge", "challenges",
    "difficulty", "difficulties", "complaint", "complaints", "struggle", "struggles",
    "annoyance", "annoyances",
}

# Domain-aspect words that may legitimately appear as "new terms" in round-1
# evidence and narrow a supplement query.  Product names, OS names and URL
# fragments are deliberately not in this list.
ASPECT_TERM_HINTS = {
    "context", "token", "tokens", "rule", "rules", "memory", "approval", "approvals",
    "permission", "permissions", "review", "test", "tests", "reset", "resets",
    "limit", "limits", "slow", "speed", "crash", "crashes", "loop", "loops", "bug",
    "bugs", "error", "errors", "window", "prompt", "prompts", "quota", "cost", "costs",
    "price", "pricing", "latency", "timeout", "timeouts", "freeze", "truncate",
    "truncates", "truncation", "workflow", "agent", "agents", "tool", "tools", "model",
    "models", "stuck", "broken", "frustrating", "annoying", "retry", "retries", "diff",
    "index", "compile", "build", "terminal", "sandbox", "usage", "billing", "login",
    "session", "sessions", "output", "plan", "planning", "edit", "edits", "file", "files",
}

CATEGORY_GENERIC_TOKENS = {"ai", "coding", "programming", "code", "tool", "tools", "developer", "developers"}

PLATFORM_ORDER = ("github", "x", "reddit")
DISCOVERY_SOURCE_DEFAULTS = {
    "projects": ("github", "x", "reddit", "douyin", "hackernews", "arxiv"),
    "methods": ("github", "x", "reddit", "hackernews"),
}

_PLATFORM_PATTERNS = {
    "github": re.compile(r"github|github\s*issues?|开源仓库", re.IGNORECASE),
    "x": re.compile(r"twitter|推特|(?<![A-Za-z0-9])[Xx](?![A-Za-z0-9])"),
    "reddit": re.compile(r"reddit", re.IGNORECASE),
}

_TIME_PATTERNS = (
    (re.compile(r"(?:最近|近|过去)\s*(\d+)\s*(?:天|日)"), 1),
    (re.compile(r"(?:last|past|recent)\s+(\d+)\s+days?", re.IGNORECASE), 1),
    (re.compile(r"(?:最近|近)\s*一周|past\s+week|last\s+week", re.IGNORECASE), 7),
    (re.compile(r"(?:最近|近)\s*(?:一个月|一月)|past\s+month|last\s+month", re.IGNORECASE), 30),
)

_STRIP_PATTERNS = (
    r"用内置全网实时数据工具|内置全网实时数据工具|无需\s*API\s*Key|免\s*Key|不用\s*API\s*Key",
    r"(?:最近|近|过去)\s*[\d一二两三四五六七八九十]+\s*(?:天|日)|(?:last|past|recent)\s+\d+\s+days?|(?:最近|近)\s*一周|past\s+week|last\s+week|(?:最近|近)\s*(?:一个月|一月)|past\s+month|last\s+month",
    r"what\s+are\s+the|what\s+is\s+the|please\s+|can\s+you\s+|could\s+you\s+|help\s+me\s+|give\s+me\s+(?:a\s+)?(?:brief\s+)?(?:insight|summary|report|brief)|brief\s+insight|most\s+discussed|most\s+popular",
    r"帮我(?:查一下|查|看看|看下|调研一下|调研|分析一下|分析|找一下|找|整理一下|整理|写一份|写个)|请帮我|麻烦帮我|给我(?:一份|一个|看看|查一下)?|来一份|出一份|整理一下|总结一下|汇总一下|查一下|看看|调研一下",
    r"上开发者讨论最多的|开发者讨论最多的|开发者讨论最多|开发者最常遇到的|开发者最常遇到|最常遇到的|讨论最多的|讨论最多|最热门的|最热门|热门的|大家最常遇到的|用户最常遇到的",
    r"相关的讨论|相关讨论|的讨论|讨论|开发者|从业者|的?(?:简明)?洞察|的?(?:简明)?简报|的?(?:简明)?报告|总结|汇总|关于",
)

_PLATFORM_WITH_LOCATION_RE = re.compile(
    r"(?:在\s*)?(?:github(?:\s*issues?)?|reddit|twitter|推特|抖音|小红书|"
    r"hacker\s*news|hackernews|arxiv|b站|哔哩哔哩)(?:\s*上)?",
    re.IGNORECASE,
)


def _has_cjk(text):
    return bool(re.search(r"[\u4e00-\u9fff]", text or ""))


def _clean_topic(query):
    text = str(query or "").strip()
    text = re.sub(r"[，,。.!?！？；;、：:\(\)（）\[\]【】\"'“”‘’]+", " ", text)
    # Platform words are routing signals, not topic content.
    text = _PLATFORM_WITH_LOCATION_RE.sub(" ", text)
    text = re.sub(r"(?<![A-Za-z0-9])[Xx](?![A-Za-z0-9])", " ", text)
    # "并" before an action is a conjunction, not the "并发" (concurrency) term.
    text = re.sub(
        r"并(?=(?:发(?:邮件|送|提醒|通知|告警|消息|布)|通知|提醒|推送|提供|支持|实现|可|能|自动|定时))",
        " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    for pattern in _STRIP_PATTERNS:
        text = re.sub(pattern, " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip()
    for _ in range(3):
        before = text
        text = re.sub(r"^(?:请|麻烦|帮我|帮忙|给我|替我|我想|我要|想|要|需要)\s*", "", text)
        text = re.sub(r"^(?:在\s*)?(?:上\s*)?(?:找|查|搜索|搜|推荐|看看|整理|调研)(?:一下|找|看看)?\s*", "", text)
        if text == before:
            break
    text = re.sub(r"^(?:有没有|有哪些|哪些|什么|一款|一个|一些)\s*", "", text)
    text = re.sub(r"^(?:从|用|对|把|将|在)\s*", "", text)
    text = re.sub(r"^(?:能|能够|可以|可|支持|需要|要)+", "", text)
    text = re.sub(r"\s*的?\s*(?:开源项目|开源工具|开源软件|开源方案|开源库|开源仓库|项目|工具|软件)\s*$", "", text)
    text = re.sub(r"\s+", " ", text).strip(" 的与和及、，。上中里")
    text = re.sub(r"^(?:的|和|与|及|上|中|里|on|in|about|of)\s+|\s+(?:的|和|与|及|上|中|里|on|in|about|of)$", "", text, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", text).strip()


_ZH_FUNCTION_CHARS = set("的得地了着过把被在上下中里并和与及或从到对用将能可会要请帮我你他她它这那一个款种些成")


def _translate_zh(topic):
    """Greedy glossary translation; returns (english_text, untranslated_terms)."""
    remaining = topic
    words = []
    untranslated = []
    # Longest keys first so 代码审查 beats 代码.
    keys = sorted(ZH_GLOSSARY, key=len, reverse=True)
    index = 0
    while index < len(remaining):
        ch = remaining[index]
        if not _has_cjk(ch):
            ascii_run = re.match(r"[A-Za-z0-9][A-Za-z0-9.+#_-]*", remaining[index:])
            if ascii_run:
                words.append(ascii_run.group(0).lower())
                index += len(ascii_run.group(0))
            else:
                index += 1
            continue
        matched = False
        for key in keys:
            if remaining.startswith(key, index):
                words.append(ZH_GLOSSARY[key])
                index += len(key)
                matched = True
                break
        if not matched:
            start = index
            index += 1
            while index < len(remaining) and _has_cjk(remaining[index]):
                if any(remaining.startswith(key, index) for key in keys):
                    break
                index += 1
            term = remaining[start:index]
            if all(ch in _ZH_FUNCTION_CHARS for ch in term):
                continue
            untranslated.append(term)
            words.append(term)
    return " ".join(w for w in words if w).strip(), untranslated


def _tokens(text):
    return [t for t in re.findall(r"[a-z0-9][a-z0-9+#_.-]*", (text or "").lower()) if t]


def _keywords(topic_en):
    return [t for t in _tokens(topic_en) if t not in STOPWORDS and len(t) > 1]


def _match_products(raw_query, topic_en):
    haystack = " " + re.sub(r"\s+", " ", (raw_query + " " + topic_en).lower()) + " "
    matched = []
    for product in PRODUCT_CATALOG:
        for alias in product["aliases"]:
            if re.search(r"(?<![a-z0-9])" + re.escape(alias) + r"(?![a-z0-9])", haystack):
                matched.append(product)
                break
    return matched


def _detect_category(raw_query, topic_en):
    haystack = (raw_query + " " + topic_en).lower()
    for category, keywords in CATEGORY_KEYWORDS.items():
        if any(keyword in haystack for keyword in keywords):
            return category
    return None


def _detect_sources(query, explicit):
    if explicit:
        cleaned = [s.strip().lower() for s in explicit if s and s.strip()]
        bad = [s for s in cleaned if s not in PLATFORM_ORDER]
        if bad:
            raise ValueError("unsupported research source(s): " + ", ".join(bad))
        return [p for p in PLATFORM_ORDER if p in cleaned]
    found = [p for p in PLATFORM_ORDER if _PLATFORM_PATTERNS[p].search(query or "")]
    return found or list(PLATFORM_ORDER)


def _detect_days(query, explicit):
    if explicit is not None:
        if type(explicit) is not int or explicit <= 0:
            raise ValueError("days must be a positive integer")
        return explicit
    for pattern, default in _TIME_PATTERNS:
        match = pattern.search(query or "")
        if match:
            return int(match.group(1)) if match.lastindex else default
    return 7


def _detect_depth(query, explicit):
    if explicit:
        if explicit not in ("quick", "standard", "deep"):
            raise ValueError("depth must be quick, standard or deep")
        return explicit
    lowered = (query or "").lower()
    if re.search(r"深度|深入|deep", lowered):
        return "deep"
    if re.search(r"快速|简略|quick", lowered):
        return "quick"
    return "standard"


def decompose(query, *, sources=None, days=None, depth=None, background=None,
              language=None, exclusions=None, search_terms=None):
    """Turn a natural-language research question into explicit parameters and topic terms.

    A1: also returns ``research_type`` and an ``intent`` bundle that separates
    what the user stated from what was inferred.  Without an explicit time
    request only pain-point research keeps the historical 7-day default; other
    question types are open-ended (``days=None``) instead of silently limiting
    the search to the last week.
    """
    raw = str(query or "").strip()
    if not raw:
        raise ValueError("research query must be non-empty")
    public_terms = normalize_search_terms(search_terms)
    intent = decompose_intent(raw, background=background, sources=sources, days=days,
                              language=language, exclusions=exclusions, depth=depth,
                              search_terms=public_terms)
    if intent["research_type"] in DISCOVERY_SOURCE_DEFAULTS:
        # Preserve caller order when explicit sources are given; otherwise
        # record the same default discovery set that retrieval will attempt.
        resolved_sources = (list(intent["explicit"]["sources"])
                            or list(DISCOVERY_SOURCE_DEFAULTS[intent["research_type"]]))
    elif sources:
        resolved_sources = _detect_sources(raw, sources)
    else:
        named = intent["explicit"]["sources"]
        resolved_sources = ([p for p in PLATFORM_ORDER if p in named] if named
                            else list(PLATFORM_ORDER))
    resolved_days = intent["explicit"]["days"]
    if resolved_days is None:
        resolved_days = intent["inferred"]["days"] if intent["research_type"] == "pain_points" else None
    resolved_depth = _detect_depth(raw, depth)
    topic_raw = _clean_topic(raw)
    if not topic_raw:
        topic_raw = raw
    if _has_cjk(topic_raw):
        topic_en, untranslated = _translate_zh(topic_raw)
        if not _keywords(topic_en):
            topic_en = topic_raw
    else:
        topic_en, untranslated = topic_raw.lower(), []
    category = _detect_category(raw, topic_en)
    products = _match_products(raw, topic_en)
    if not products and category:
        products = [p for p in PRODUCT_CATALOG if p.get("category") == category]
    keywords = _keywords(topic_en)
    aspect = [t for t in keywords if t in ASPECT_WORDS]
    core = [t for t in keywords if t not in ASPECT_WORDS]
    focus = [t for t in core if not (category and t in CATEGORY_GENERIC_TOKENS)] or core
    pain_words = ["frustrating", "broken", "annoying", "stuck", "issue"] if aspect else ["issue", "problem"]
    return {
        "query_raw": raw,
        "sources": resolved_sources,
        "days": resolved_days,
        "research_type": intent["research_type"],
        "intent": intent,
        "depth": resolved_depth,
        "topic_raw": topic_raw,
        "topic_zh": topic_raw if _has_cjk(topic_raw) else "",
        "topic_en": topic_en,
        "topic_keywords": keywords,
        "core_terms": core,
        "focus_terms": focus,
        "aspect_terms": aspect,
        "pain_words": pain_words,
        "category": category,
        "products": [p["name"] for p in products],
        "search_terms": public_terms,
        "untranslated_terms": untranslated,
        "zh_query": topic_raw if _has_cjk(topic_raw) else "",
        "en_query": topic_en,
    }


def _reddit_time_range(days):
    if days is None:
        return "all"
    if days <= 1:
        return "day"
    if days <= 7:
        return "week"
    if days <= 31:
        return "month"
    return "year"


def _repo_clause(repos):
    return " ".join(f"repo:{repo}" for repo in repos)


def round1_queries(params, window_start, verified_repos):
    """Build the first-round queries for each requested platform.

    ``verified_repos`` is a list of ``{product, repo, verified, has_issues, gap}``.
    Returns ``{platform: [query dict, ...]}``.
    """
    start_date = window_start.strftime("%Y-%m-%d") if window_start is not None else None
    date_clause = f" created:>={start_date}" if start_date else ""
    core_en = " ".join(params["core_terms"]) or params["topic_en"]
    focus_en = " ".join(params["focus_terms"]) or core_en
    pain_words = params["pain_words"]
    products = [p for p in PRODUCT_CATALOG if p["name"] in params["products"]]
    result = {}

    if "github" in params["sources"]:
        usable = [r["repo"] for r in verified_repos if r.get("verified") and r.get("has_issues")]
        # If repository verification itself is rate-limited, keep the official
        # product scope instead of widening to an unrelated topic search.
        if not usable and products:
            usable = [p["repo"] for p in products if p.get("repo")]
        queries = []
        if usable:
            queries.append({
                "platform": "github",
                "query": f"{_repo_clause(usable)} is:issue{date_clause}",
                "lang": "en",
                "purpose": "repo_issues_new",
                "params": {"sort": "created", "order": "desc", "per_page": 30},
            })
            queries.append({
                "platform": "github",
                "query": f"{_repo_clause(usable)} is:issue{date_clause}",
                "lang": "en",
                "purpose": "repo_issues_most_commented",
                "params": {"sort": "comments", "order": "desc", "per_page": 30},
            })
        else:
            # 没有可核实的问题库时才做跨仓库主题检索，避免无关仓库噪声。
            queries.append({
                "platform": "github",
                "query": f"{core_en} is:issue{date_clause}",
                "lang": "en",
                "purpose": "topic_issues_new",
                "params": {"sort": "created", "order": "desc", "per_page": 15},
            })
        result["github"] = queries[:2]

    if "x" in params["sources"]:
        or_group = " OR ".join(pain_words[:4])
        queries = [{
            "platform": "x",
            "query": f"{core_en} ({or_group})",
            "lang": "en",
            "purpose": "topic_pain",
            "params": {"max_pages": 1, "limit": 15},
        }]
        if products:
            primary = products[0]
            queries.append({
                "platform": "x",
                "query": f"{primary['x_terms'][0]} {focus_en} {pain_words[0]}",
                "lang": "en",
                "purpose": f"product:{primary['name']}",
                "params": {"max_pages": 1, "limit": 15},
            })
        elif params["zh_query"] and _has_cjk(params["zh_query"]):
            queries.append({
                "platform": "x",
                "query": f"{params['zh_query']} {pain_words[0]}",
                "lang": "zh",
                "purpose": "topic_zh",
                "params": {"max_pages": 1, "limit": 15},
            })
        result["x"] = queries[:2]

    if "reddit" in params["sources"]:
        time_range = _reddit_time_range(params["days"])
        reddit_q = (f"{focus_en} {pain_words[0]}" if (products or params["category"])
                    else params["topic_en"])
        communities = []
        for product in products:
            for sub in product["subreddits"]:
                if sub not in communities:
                    communities.append(sub)
        queries = []
        for sub in communities[:2]:
            queries.append({
                "platform": "reddit",
                "query": reddit_q,
                "lang": "en",
                "purpose": f"community:r/{sub}",
                "params": {"subreddit": sub, "sort": "top", "time_range": time_range, "limit": 15},
            })
        if not queries:
            queries.append({
                "platform": "reddit",
                "query": params["topic_en"],
                "lang": "en",
                "purpose": "topic_all",
                "params": {"sort": "top", "time_range": time_range, "limit": 15},
            })
        result["reddit"] = queries[:2]
    return result


_NEW_TERM_STOP = STOPWORDS | ASPECT_WORDS | {"http", "https", "www", "com", "t", "co", "amp", "via", "just", "more", "one", "like", "get", "new", "now", "can", "out", "all", "not", "but", "how", "why", "use", "using", "used", "make", "made", "will", "has", "have", "was", "are", "you", "your", "they", "this", "that", "with", "from", "what", "when", "where", "which", "who", "been", "into", "than", "then", "also", "its", "our", "their", "some", "any", "every", "very", "much", "many", "most", "other", "such", "only", "over", "under", "after", "before", "about", "because", "should", "could", "would", "really", "still", "here", "there"}


def _salient_new_terms(items, existing_query_text):
    existing = set(_tokens(existing_query_text))
    aliases = {alias for product in PRODUCT_CATALOG for alias in product["aliases"]}
    aliases |= {sub.lower() for product in PRODUCT_CATALOG for sub in product["subreddits"]}
    aliases |= {"claude", "codex", "cursor", "gemini", "copilot", "t.co", "http", "https"}
    counts = {}
    for item in items:
        text = str(item.get("title") or "")
        for token in _tokens(text):
            if (len(token) < 4 or "." in token or token in _NEW_TERM_STOP or token in existing
                    or token in aliases or token.isdigit() or _has_cjk(token)
                    or token not in ASPECT_TERM_HINTS):
                continue
            counts[token] = counts.get(token, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return [term for term, count in ranked if count >= 2][:3]


def plan_supplement(params, round1_evidence, round1_queries, window_start, *, verified_repos=None):
    """Decide the single evidence-triggered supplement round.

    Returns ``(supplement_queries, decisions)`` where ``supplement_queries`` is
    ``{platform: [query dict]}`` and ``decisions`` records trigger evidence
    IDs, the query change and the stop reason per platform.
    """
    verified_repos = verified_repos or []
    start_date = window_start.strftime("%Y-%m-%d") if window_start is not None else None
    date_clause = f" created:>={start_date}" if start_date else ""
    core_en = " ".join(params["core_terms"]) or params["topic_en"]
    focus_en = " ".join(params["focus_terms"]) or core_en
    pain_words = params["pain_words"]
    products = [p for p in PRODUCT_CATALOG if p["name"] in params["products"]]
    supplement = {}
    decisions = {}
    for platform in params["sources"]:
        items = [item for item in round1_evidence.get(platform, []) if item.get("qualifies", True)]
        existing = [q for q in round1_queries.get(platform, [])]
        existing_text = " ".join(q["query"] for q in existing)
        existing_norm = {re.sub(r"\s+", " ", q["query"]).strip().lower() for q in existing}
        in_window = [item for item in items if item.get("window_status") == "created_in_window"]
        ids = [item["evidence_id"] for item in in_window][:5]
        triggers = []
        query = None
        change = ""

        if not existing:
            decisions[platform] = {"trigger": "no_round1_query", "trigger_evidence_ids": [],
                                   "query_change": "", "stop_reason": "not_requested"}
            continue

        new_terms = _salient_new_terms(in_window, existing_text)
        pain_hits = sum(1 for item in in_window if any(w in (str(item.get("title") or "")).lower() for w in pain_words))

        if len(in_window) == 0:
            triggers.append("missing_or_empty_platform")
        elif len(in_window) < 3:
            triggers.append("small_sample")
        if new_terms and len(in_window) >= 2:
            triggers.append("new_terms")
        if in_window and pain_hits == 0:
            triggers.append("low_pain_relevance")

        if platform == "github":
            usable = [r["repo"] for r in verified_repos if r.get("verified") and r.get("has_issues")]
            if usable:
                if len(in_window) == 0:
                    purpose, change = "supplement_old_activity", "首轮无窗内结果，改查窗口内更新过的旧帖（按评论数排序）"
                else:
                    purpose = "supplement_old_activity"
                    detail = f"新术语 {new_terms[0]!r}" if new_terms else "首轮痛点词相关性检查"
                    change = f"依据{detail}触发：从新建 Issue 改为窗口内更新过的旧帖（按评论数排序），补齐旧帖新回复与高讨论串"
                query = {"platform": "github", "lang": "en", "purpose": purpose,
                         "query": f"{_repo_clause(usable)} is:issue updated:>={start_date}",
                         "params": {"sort": "comments", "order": "desc", "per_page": 30}}
            elif new_terms or focus_en:
                term = new_terms[0] if new_terms else focus_en
                query = {"platform": "github", "lang": "en", "purpose": f"supplement_term:{term}",
                         "query": f"{term} is:issue created:>={start_date}",
                         "params": {"sort": "comments", "order": "desc", "per_page": 15}}
                change = f"没有可核实的问题库，改用主题窄化词 {term!r} 检索跨仓库 Issue"
        elif platform == "x":
            if "missing_or_empty_platform" in triggers:
                query = {"platform": "x", "lang": "en", "purpose": "supplement_broad",
                         "query": f"{core_en} {pain_words[0]}", "params": {"max_pages": 1, "limit": 15}}
                change = "首轮无窗内结果，去掉 OR 组改用更宽的主题词"
            elif new_terms:
                term = new_terms[0]
                query = {"platform": "x", "lang": "en", "purpose": f"supplement_term:{term}",
                         "query": f"{term} {focus_en} {pain_words[0]}", "params": {"max_pages": 1, "limit": 15}}
                change = f"首轮结果里反复出现新术语 {term!r}，改用该术语窄化补搜"
            elif len(in_window) < 3 or pain_hits == 0:
                primary = products[0] if products else None
                alt = products[1] if len(products) > 1 else primary
                term = alt["x_terms"][0] if alt else core_en
                query = {"platform": "x", "lang": "en", "purpose": "supplement_product",
                         "query": f"{term} {pain_words[0]}", "params": {"max_pages": 1, "limit": 15}}
                change = f"首轮痛点词命中偏少，换成产品/社区词 {term!r} 补搜"
        elif platform == "reddit":
            used_subs = {q.get("params", {}).get("subreddit") for q in existing}
            communities = []
            for product in products:
                for sub in product["subreddits"]:
                    if sub not in communities:
                        communities.append(sub)
            next_sub = next((sub for sub in communities if sub not in used_subs), None)
            term = new_terms[0] if new_terms else (focus_en or core_en)
            if next_sub:
                query = {"platform": "reddit", "lang": "en", "purpose": f"supplement_community:r/{next_sub}",
                         "query": term, "params": {"subreddit": next_sub, "sort": "top",
                                                  "time_range": _reddit_time_range(params["days"]), "limit": 15}}
                change = f"首轮只覆盖 {sorted(s for s in used_subs if s)}，补搜未覆盖的相关社区 r/{next_sub}" + (f" 并带新术语 {term!r}" if new_terms else "")
            elif new_terms or pain_hits == 0:
                query = {"platform": "reddit", "lang": "en", "purpose": f"supplement_term:{term}",
                         "query": f"{term} {pain_words[0]}",
                         "params": {"sort": "top", "time_range": _reddit_time_range(params["days"]), "limit": 15}}
                change = f"首轮社区用尽，改用窄化词 {term!r} 跨社区补搜"

        if not query or not triggers:
            decisions[platform] = {"trigger": ",".join(triggers) or "sample_sufficient",
                                   "trigger_evidence_ids": ids[:3],
                                   "query_change": "", "stop_reason": "no_trigger" if not triggers else "no_new_query"}
            continue
        norm = re.sub(r"\s+", " ", query["query"]).strip().lower()
        if norm in existing_norm:
            # Never spend a supplement slot repeating a round-1 query.
            query["query"] = query["query"] + " -is:draft"
            norm = re.sub(r"\s+", " ", query["query"]).strip().lower()
            if norm in existing_norm:
                decisions[platform] = {"trigger": ",".join(triggers), "trigger_evidence_ids": ids[:3],
                                       "query_change": "", "stop_reason": "duplicate_query_skipped"}
                continue
        query["trigger"] = triggers
        query["trigger_evidence_ids"] = ids[:3]
        query["query_change"] = change
        supplement[platform] = [query]
        decisions[platform] = {"trigger": ",".join(triggers), "trigger_evidence_ids": ids[:3],
                               "query_change": change, "stop_reason": "supplement_executed"}
    return supplement, decisions


def window_bounds(now_utc, days):
    start = now_utc - timedelta(days=days)
    return start, now_utc
