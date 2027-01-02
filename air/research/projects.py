"""B1/B2/B3: multi-path project/method discovery with typed verification.

Design goals
------------
* B1 start from concept/mechanism queries on GitHub repository search (not
  only issues), read README / tree / releases for implementation evidence,
  expand along owner repos, README links and substantively different forks,
  dedupe visited nodes, stop cycles and prune off-topic branches.
* B2 try social discovery (X, Reddit, Douyin; plus HN/arXiv when useful) in
  the first round for project/practice research, rewrite queries into
  community wording, extract repo links and aliases from posts, then verify
  repos and implementation evidence.  Never run foreign code.
* B3 keep a per-round coverage ledger and finish by coverage, not by a fixed
  article count: necessary sources attempted, independent projects counted
  once, reposts/cycles/substantive differences tracked, gaps classified.

The live backend only uses free public endpoints or the already configured
optional channels.  Every backend call is injectable so offline tests can
simulate hidden-style samples deterministically.
"""

import hashlib
import html
import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from ..errors import classify
from .budget import BudgetExhausted, limits_for_depth
from .plan import DISCOVERY_SOURCE_DEFAULTS
from .review import normalize_quote_text


DISCOVERY_LIMITS = {
    "quick": {"max_requests": 12, "read_depth": 1, "expand_seeds": 1},
    "standard": {"max_requests": 30, "read_depth": 2, "expand_seeds": 3},
    "deep": {"max_requests": 60, "read_depth": 3, "expand_seeds": 5},
}

_CODE_EXTENSIONS = (
    ".py", ".js", ".ts", ".tsx", ".jsx", ".go", ".rs", ".java", ".kt", ".c", ".cc",
    ".cpp", ".h", ".hpp", ".cs", ".rb", ".php", ".swift", ".sh", ".bash", ".ipynb",
    ".lua", ".r", ".scala", ".vue", ".svelte", ".sql", ".yaml", ".yml", ".toml",
)
_DOC_EXTENSIONS = (".md", ".mdx", ".rst", ".txt", ".adoc")

_ZH_TO_EN = {
    "自我进化": ["self-evolving", "self-improving", "self-evolution", "self-improvement"],
    "自我改进": ["self-improving", "self-improvement"],
    "自我提升": ["self-improving", "self-improvement"],
    "自我反思": ["self-reflection", "reflection"],
    "自我修改": ["self-modifying", "self-modification"],
    "智能体": ["agent", "agents"],
    "代理": ["agent"],
    "开源项目": ["open source"],
    "开源": ["open source"],
    "项目": ["project"],
    "提示词": ["prompt", "prompts"],
    "提示": ["prompt"],
    "写作": ["writing"],
    "文案": ["copywriting"],
    "编程": ["coding"],
    "教程": ["guide", "tutorial"],
    "指南": ["guide"],
    "最佳实践": ["best practices"],
    "框架": ["framework"],
    "记忆": ["memory"],
    "反思": ["reflection"],
    "复盘": ["retrospective", "reflection"],
    "学习": ["learning"],
    "失败": ["failure", "failed tasks"],
    "工作流": ["workflow"],
    "自动化": ["automation"],
    "工具": ["tools"],
    "阅读器": ["reader"],
    "搜索引擎": ["search engine"],
    "知识库": ["knowledge base"],
    "本地": ["local"],
    "部署": ["deployment"],
    "插件": ["plugin"],
    "数据库": ["database"],
    "向量": ["vector"],
    "检索": ["retrieval"],
    "评测": ["evaluation", "benchmark"],
    "多智能体": ["multi-agent"],
    "多代理": ["multi-agent"],
    "规划": ["planning"],
    "推理": ["reasoning"],
    "代码生成": ["code generation"],
    "代码审查": ["code review"],
    "测试": ["testing"],
    "调试": ["debugging"],
    "自己部署": ["self-hosted", "self hosted"],
    "自行部署": ["self-hosted", "self hosted"],
    "自建部署": ["self-hosted", "self hosted"],
    "网页内容变化": ["website change", "website content change"],
    "网页变化": ["website change"],
    "网站页面更新": ["website page update", "website update"],
    "网页更新": ["website update", "page update"],
    "商品价格变化": ["product price change", "price change"],
    "价格变化": ["price change"],
    "邮件提醒": ["email alerts", "email alert", "email notification"],
    "发邮件提醒": ["email notification", "email notifications", "email alerts", "email alert"],
    "邮件通知": ["email notifications", "email notification"],
    "邮件告警": ["email alerts", "email alert"],
    "监控": ["monitoring", "monitor"],
    "监测": ["monitoring", "monitor"],
    "追踪": ["tracking", "track"],
    "检测": ["detection", "detect"],
    "网页": ["website", "web page"],
    "页面": ["page"],
    "网站": ["website"],
    "内容": ["content"],
    "变化": ["changes", "change"],
    "更新": ["updates", "update"],
    "提醒": ["alerts", "alert"],
    "通知": ["notifications", "notification"],
    "告警": ["alerts", "alert"],
    "邮件": ["email"],
    "发送": ["send"],
    "商品": ["product"],
    "价格": ["price"],
    "库存": ["inventory"],
    "离线": ["offline", "local"],
    "会议录音": ["meeting recording"],
    "文字": ["text", "transcript"],
    "说话人": ["speaker", "diarization"],
    "转写": ["transcription", "transcribe"],
    "区分": ["diarization", "distinguish"],
    "扫描合同": ["scanned contract"],
    "表格": ["table", "spreadsheet"],
    "提取": ["extract", "extraction"],
    "照片": ["photos", "images"],
    "植物": ["plants"],
    "识别": ["recognition", "identify"],
    "树莓派": ["raspberry pi"],
    "人脸门禁": ["face access control"],
    "运行": ["run"],
    "预测": ["prediction", "predict"],
    "手环": ["wearable"],
    "睡眠": ["sleep"],
    "周期": ["cycle"],
    "数据": ["data"],
    "定时": ["scheduled"],
    "日程": ["schedule", "calendar"],
}

_TERM_VARIANTS = {
    "self-evolving": ("self-evolving", "self evolving", "self-evolve", "self evolve", "self-evolution",
                      "self evolution", "evolve itself", "evolving itself", "自我进化"),
    "self-improving": ("self-improving", "self improving", "self-improve", "self improvement",
                       "improve itself", "improving itself", "自我改进", "自我提升"),
    "self-evolution": ("self-evolution", "self evolution", "self-evolving", "evolution of agents"),
    "self-improvement": ("self-improvement", "self improvement", "self-improving"),
    "agent": ("agent", "agents", "智能体", "代理"),
    "agents": ("agent", "agents", "智能体"),
    "prompt": ("prompt", "prompts", "提示词", "提示"),
    "prompts": ("prompt", "prompts", "提示词"),
    "writing": ("writing", "write", "写作", "文案"),
    "coding": ("coding", "code", "programming", "编程"),
}

_IMPLEMENTATION_HINTS = (
    "reflect", "reflection", "memory", "learn", "learning", "feedback", "critique", "evolve",
    "evolving", "evolution", "improve", "improvement", "experience", "trajectory", "optimize",
    "optimizer", "update", "rewrite", "self_modify", "self-modify", "selfmodify", "agents",
    "agent", "pipeline", "loop", "archive", "lessons", "skill", "skills", "knowledge",
)
_METHOD_HINTS = (
    "prompt", "example", "examples", "template", "technique", "pattern", "step", "steps",
    "guide", "tip", "tips", "best practice", "principle", "role", "context", "constraint",
    "structure", "chain", "few-shot", "zero-shot", "clarify", "checklist", "avoid", "mistake",
    "before", "after", "示例", "技巧", "方法", "步骤",
)

_SOCIAL_PLATFORMS = ("x", "reddit", "douyin", "hackernews", "arxiv")
_GITHUB_URL_RE = re.compile(r"https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)")
_BACKTICK_REPO_RE = re.compile(r"`([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)`")
_REPO_CLAUSE_RE = re.compile(
    r"(?<![A-Za-z])(?:repo|repository|github(?:\.com/)?)\s*[:：]?\s*"
    r"([A-Za-z0-9_-][A-Za-z0-9_.-]*/[A-Za-z0-9_.-]+)", re.IGNORECASE)
_ALIAS_RES = (
    re.compile(r"(?:called|named|try|project|tool|library|framework)\s+[\"“'「]?([A-Z][A-Za-z0-9_.-]{2,30})", re.IGNORECASE),
    re.compile(r"(?:名为|叫做|叫|试试|项目|工具|框架)\s*[\"“'「]?([A-Za-z][A-Za-z0-9_.-]{2,30}|[\u4e00-\u9fff]{2,8})"),
    re.compile(r"[「“\"']([A-Z][A-Za-z0-9_.-]{2,30})[」”\"']"),
)
_PLATFORM_MENTION_RE = re.compile(
    r"(?:在\s*)?(?:github(?:\s*issues?)?|reddit|twitter|推特|抖音|小红书|"
    r"hacker\s*news|hackernews|arxiv|b站|哔哩哔哩)(?:\s*上)?",
    re.IGNORECASE,
)


# ------------------------------------------------------------------ terms/queries

def _cjk_runs(text):
    return re.findall(r"[\u4e00-\u9fff]+", str(text or ""))


def _has_cjk(text):
    return bool(re.search(r"[\u4e00-\u9fff]", str(text or "")))


_GENERIC_EN_TERMS = {"tools", "tool", "project", "projects", "open source", "open", "source",
                     "software", "app", "application", "system", "platform", "library", "package",
                     "solution", "service", "repo", "repository"}

# Request boilerplate and generic object words removed before extracting the
# actual topic from a Chinese question.  None of these entries names a domain:
# they are how people phrase "find me an open-source thing that ...".
_ZH_BOILERPLATE = (
    "帮我找一下", "帮我查一下", "帮我看看", "帮我找", "帮我查", "帮我搜索", "请帮我", "麻烦帮我", "帮我",
    "麻烦", "请问", "我想找", "我想查", "想找", "想要", "需要找", "求推荐", "推荐一下", "推荐",
    "有没有", "有哪些", "哪些", "什么", "一下", "关于", "相关", "适合", "用来", "用于",
    "可以做", "能做", "能够", "可以", "需要", "支持", "实现", "最好", "好用", "免费",
    "开源项目", "开源工具", "开源软件", "开源方案", "开源库", "开源仓库", "开源",
    "项目", "工具", "软件", "平台", "应用", "程序", "方案", "产品", "系统", "仓库",
    "开源版", "的", "了", "吗", "呢",
)
_ZH_CONNECTORS = tuple("把并且和与及或从在里，,。；;：:！!？?、（）()【】[]\"'“”‘’\n\t")
# Generic action words.  They are kept for query/constraint context (a query
# may still include the most specific one), and removed for the relaxed query
# or when they end up alone.
_ZH_SOFT_VERBS = (
    "转写", "转录", "转换", "转成", "翻译", "识别", "辨认", "提取", "抽取", "区分", "分离",
    "标注", "分析", "生成", "汇总", "总结", "摘要", "搜索", "检索", "管理", "编辑", "检测",
    "分类", "匹配", "导出", "同步", "备份", "下载", "播放", "录制", "转码", "压缩", "加密",
    "解密", "处理", "整理", "读取", "解析", "校对", "审核", "审查", "比较", "对比", "监控",
    "追踪", "发现", "部署", "安装", "运行", "调用", "创建", "构建", "搭建", "托管",
)
_ZH_VERB_PRIORITY = (
    "转写", "转录", "识别", "提取", "抽取", "区分", "分离", "翻译", "标注", "解析", "解析",
    "汇总", "总结", "生成", "检测", "分类", "匹配", "扫描", "转换",
)
_ZH_SELF_PREFIXES = ("自己", "自行", "自建")
_GENERIC_QUERY_VERBS = {"部署", "自己部署", "自行部署", "自建部署", "自己搭建", "自行搭建",
                        "自己托管", "安装"}
_GENERIC_CORE_CONSTRAINTS = {"部署", "自己部署", "自行部署", "自建部署", "自己搭建", "自行搭建",
                             "自己托管", "安装", "下载", "运行"}
_LOW_SIGNAL_VERBS = {"处理", "使用", "运行", "调用", "读取", "整理", "发现", "创建", "构建",
                     "管理", "编辑", "搜索", "检索", "分析", "比较", "对比"}
# Bilingual synonyms used only to match hard constraints against candidate
# text (README/tree/description).  Unknown phrases simply fall back to literal
# matching, so unseen topics still work without adding entries here.
_CONSTRAINT_SYNONYMS = {
    "离线": ("offline", "local", "本地", "断网", "无需联网", "no internet", "on-premise", "on-prem", "私有化"),
    "本地": ("offline", "local", "本地部署", "on-premise"),
    "会议录音": ("会议音频", "会议录音转写", "会议转写", "meeting recording", "meeting audio",
                 "meeting transcription", "meeting transcription"),
    "会议音频": ("会议录音", "meeting audio", "meeting recording"),
    "说话人": ("发言人", "speaker", "diarization", "diarisation", "说话人分离", "说话人识别",
               "speaker separation", "speaker identification"),
    "文字": ("文本", "字幕", "transcript", "transcription", "text", "subtitle", "caption"),
    "音频": ("语音", "audio", "voice", "speech"),
    "语音": ("音频", "audio", "voice", "speech"),
    "视频": ("video", "影片"),
    "字幕": ("subtitle", "captions", "字幕翻译", "subtitle translation"),
    "照片": ("图片", "图像", "相片", "photo", "image", "picture", "camera"),
    "图片": ("照片", "图像", "image", "photo", "picture"),
    "植物": ("花卉", "花草", "plant", "plants", "flower", "leaf", "tree"),
    "识别": ("辨认", "鉴定", "identify", "identification", "recognition", "recognize", "detect", "detection"),
    "扫描合同": ("合同扫描", "扫描件合同", "scanned contract", "contract scan", "scan contract",
                 "scanned agreement", "扫描 合同"),
    "合同": ("contract", "agreement", "协议"),
    "扫描": ("scan", "scanned", "scanner", "扫描件"),
    "表格": ("表单", "table", "tables", "spreadsheet", "excel", "表格提取", "table extraction"),
    "转写": ("转录", "transcribe", "transcription", "speech to text", "speech-to-text", "asr", "文字转录"),
    "自己部署": ("self-hosted", "self hosted", "self-host", "self host", "deploy", "deployment",
                 "docker", "docker compose", "本地部署"),
    "自行部署": ("self-hosted", "self hosted", "self-host", "self host", "deploy", "deployment", "docker"),
    "自建部署": ("self-hosted", "self hosted", "self-host", "self host", "deploy", "deployment", "docker"),
    "部署": ("self-hosted", "self hosted", "self-host", "self host", "deploy", "deployment", "docker"),
    "网页内容变化": ("website change", "website changes", "website content change",
                     "website content changes", "web page change", "web page changes",
                     "webpage change", "webpage changes", "page update", "page updates",
                     "website update", "website updates"),
    "网页变化": ("website change", "website changes", "web page change", "webpage change",
                 "page update", "page updates", "website update", "website updates"),
    "网站页面更新": ("website page update", "website update", "page update", "page change",
                     "website change", "content change"),
    "网页更新": ("website update", "website updates", "page update", "page updates"),
    "商品价格变化": ("price change", "price changes", "price drop", "price drops",
                     "product price change", "price tracking"),
    "价格变化": ("price change", "price changes", "price drop", "price drops"),
    "邮件提醒": ("email alert", "email alerts", "email notification", "email notifications",
                 "email notify", "notify by email", "send email", "mail alert", "邮件通知", "邮件提醒"),
    "发邮件提醒": ("email alert", "email alerts", "email notification", "email notifications",
                   "send email", "send email alerts", "notify by email", "mail alert", "email"),
    "邮件通知": ("email notification", "email notifications", "email alert", "email alerts",
                 "notify by email", "send email"),
    "邮件告警": ("email alert", "email alerts", "email notification", "email notifications",
                 "notify by email"),
    "监控": ("monitor", "monitoring", "watch", "watching", "detect changes", "track changes", "检测"),
    "监测": ("monitor", "monitoring", "watch", "watching", "track changes"),
    "检测": ("detect", "detection", "monitor", "monitoring"),
    "通知": ("notification", "notifications", "notify", "alert", "alerts"),
    "提醒": ("alert", "alerts", "notification", "notifications", "notify"),
    "告警": ("alert", "alerts", "notification", "notifications"),
    "发送": ("send",),
    "邮件": ("email", "e-mail", "mail"),
    "网页": ("website", "web page", "webpage", "web"),
    "页面": ("page", "pages"),
    "网站": ("website", "site"),
    "内容": ("content",),
    "变化": ("change", "changes", "update", "updates"),
    "更新": ("update", "updates", "change", "changes"),
    "定时": ("scheduled", "schedule", "cron", "periodic", "interval"),
    "商品": ("product", "products", "item", "items"),
    "价格": ("price", "prices", "cost"),
    "区分": ("diarization", "diarisation", "separate", "distinguish"),
    "提取": ("extract", "extraction"),
    "树莓派": ("raspberry pi", "raspberry-pi"),
    "人脸门禁": ("face access control", "face gate", "face access"),
    "运行": ("run", "running", "runs"),
    "日程": ("schedule", "calendar", "appointment"),
}


def chinese_query_parts(text):
    """Split a Chinese request into topic pieces and generic action verbs.

    Example (purely structural, no domain dictionary):
      "帮我找能离线把会议录音转写成文字并区分说话人的开源项目"
      -> pieces ["离线", "会议录音", "文字", "说话人"], verbs ["转写", "区分"]
    """
    raw_text = str(text or "")
    raw_text = _PLATFORM_MENTION_RE.sub(" ", raw_text)
    raw_text = re.sub(r"\s+", " ", raw_text).strip()
    # Drop the request prefix, then replace boilerplate/generic nouns and
    # connectors with a separator so topic pieces can be recovered in order.
    for _ in range(3):
        before = raw_text
        raw_text = re.sub(r"^(?:请|麻烦|帮我|帮忙|给我|替我|我想|我要|想|求|要|需要)+", "", raw_text.strip())
        raw_text = re.sub(r"^(?:在|从|于)\s*(?:上|里|中)?\s*", "", raw_text)
        raw_text = re.sub(r"^(?:找|查|搜索|搜|推荐|看看|调研)(?:一下|找|看看)?\s*", "", raw_text)
        if raw_text == before:
            break
    raw_text = re.sub(r"^(?:有没有|有哪些|哪些|什么|一款|一个|一些)\s*", "", raw_text)
    raw_text = re.sub(r"^(?:能不能|能否|能|可|可以|能够|支持|需要|要|想要|会)+", "", raw_text)
    cleaned = raw_text
    for phrase in sorted(_ZH_BOILERPLATE, key=len, reverse=True):
        cleaned = cleaned.replace(phrase, "|")
    # "并" is a conjunction only before an action verb; keep words such as
    # "并发编程" or "并发控制" intact instead of splitting them into "发编程".
    verb_alt = "|".join(sorted((re.escape(v) for v in _ZH_SOFT_VERBS), key=len, reverse=True))
    cleaned = re.sub(
        r"并(?=(?:" + verb_alt + r")|发(?:邮件|送|提醒|通知|告警|消息|布)|通知|提醒|发送|推送|"
        r"提供|支持|实现|可|能|自动|定时)",
        "|", cleaned)
    # Separate generic action verbs first (so e.g. 上传/下载 stay whole), then
    # split on structural connectors.
    marked = ""
    index = 0
    while index < len(cleaned):
        hit = next((verb for verb in _ZH_SOFT_VERBS if cleaned.startswith(verb, index)), None)
        if hit:
            marked += "|" + hit + "|"
            index += len(hit)
        else:
            marked += cleaned[index]
            index += 1
    cleaned = marked
    for mark in tuple(m for m in _ZH_CONNECTORS if m != "并") + ("上", "中"):
        cleaned = cleaned.replace(mark, "|")
    # Handle common result/degree complements that stay attached to a phrase.
    cleaned = re.sub(r"(?<=[\u4e00-\u9fff])成(?=[\u4e00-\u9fff])", "成|", cleaned)
    raw_pieces = []
    for run in re.split(r"\|+", cleaned):
        run = run.strip()
        if not run:
            continue
        for sub in re.findall(r"[\u4e00-\u9fff]+|[A-Za-z0-9+#._-]+", run):
            buffer = ""
            index = 0
            while index < len(sub):
                hit = next((verb for verb in _ZH_SOFT_VERBS if sub.startswith(verb, index)), None)
                if hit:
                    if buffer:
                        raw_pieces.append(buffer)
                        buffer = ""
                    raw_pieces.append(hit)
                    index += len(hit)
                else:
                    buffer += sub[index]
                    index += 1
            if buffer:
                raw_pieces.append(buffer)
    merged = []
    index = 0
    while index < len(raw_pieces):
        piece = raw_pieces[index]
        if (piece in _ZH_SELF_PREFIXES and index + 1 < len(raw_pieces)
                and raw_pieces[index + 1] in _ZH_SOFT_VERBS):
            merged.append(piece + raw_pieces[index + 1])
            index += 2
            continue
        if piece in _ZH_SELF_PREFIXES:
            index += 1
            continue
        merged.append(piece)
        index += 1
    pieces, verbs = [], []
    for piece in merged:
        piece = piece.strip("的与和及把从在")
        if piece.startswith("成") and len(piece) > 2:
            piece = piece[1:]
        if len(piece) < 2 or piece in _GENERIC_EN_TERMS:
            continue
        if piece in _ZH_SOFT_VERBS or any(piece == prefix + verb for prefix in _ZH_SELF_PREFIXES
                                           for verb in _ZH_SOFT_VERBS):
            if piece not in verbs:
                verbs.append(piece)
        elif piece not in pieces:
            pieces.append(piece)
    return pieces, verbs


def _select_zh_query_parts(pieces, verbs):
    ranked = sorted(enumerate(pieces), key=lambda pair: (-len(pair[1]), pair[0]))
    top = [piece for _, piece in ranked[:2]]
    preferred = [v for v in verbs if v not in _GENERIC_QUERY_VERBS]
    verb = (next((v for v in _ZH_VERB_PRIORITY if v in preferred), None)
            or (preferred[0] if preferred else (verbs[0] if verbs else None)))
    primary = top + ([verb] if verb and verb not in top else [])
    broad = top[:1] if len(top) == 2 and not verb else top
    return primary, broad


def derive_search_terms(plan):
    """Return ordered bilingual English search terms derived from the plan."""
    terms = []

    def add(term):
        term = str(term or "").strip().lower()
        if (term and term not in terms and term not in ("open source", "project", "github")
                and term not in _GENERIC_EN_TERMS):
            terms.append(term)

    for term in plan.get("topic_keywords") or []:
        add(term)
    for term in plan.get("core_terms") or []:
        add(term)
    cjk_text = " ".join(_cjk_runs(plan.get("topic_raw") or ""))
    for zh in sorted(_ZH_TO_EN, key=len, reverse=True):
        if zh in cjk_text:
            for en in _ZH_TO_EN[zh]:
                add(en)
    for hint in _explicit_search_terms(plan):
        add(hint)
    for junk in ("how", "better", "write", "writing", "best", "about", "find"):
        if junk in terms and len(terms) > 1:
            terms.remove(junk)
    return terms


def _explicit_search_terms(plan):
    """Return public terms only from the dedicated explicit entry point.

    ``--background`` is intentionally never inspected.  Older plans that only
    stored marker prose under ``background`` therefore replay with zero public
    hints; their owner must migrate those terms into ``--search-terms``.
    """
    if not isinstance(plan, dict):
        return []
    raw = plan.get("search_terms")
    if raw is None:
        raw = ((plan.get("intent") or {}).get("explicit") or {}).get("search_terms")
    if not raw:
        return []
    from .intent import normalize_search_terms
    try:
        return normalize_search_terms(raw)
    except ValueError:
        return []


def _stem_token(token):
    """Small deterministic English stemmer for quote/term comparison."""
    text = str(token or "").lower()
    if len(text) > 5 and text.endswith("ies"):
        text = text[:-3] + "y"
    elif len(text) > 5 and text.endswith("ing"):
        text = text[:-3]
    elif len(text) > 5 and text.endswith("ers"):
        text = text[:-3]
    elif len(text) > 5 and text.endswith("er"):
        text = text[:-2]
    elif len(text) > 5 and text.endswith("ed"):
        text = text[:-2]
    elif len(text) > 4 and text.endswith("es"):
        text = text[:-2]
    elif len(text) > 3 and text.endswith("s"):
        text = text[:-1]
    if len(text) > 4 and text.endswith("al"):
        text = text[:-2]
    if len(text) > 3 and text.endswith("e"):
        text = text[:-1]
    return text


def _private_background_spans(plan, public_terms):
    """Tokens from ordinary (unmarked) background that must never leave.

    This is a defence-in-depth guard for outbound search queries.  Legitimate
    query vocabulary (the user's question, its glossary translations and the
    explicitly marked public terms) is allow-listed, so a background note that
    happens to mention a common word also present in the question cannot
    suppress the query.  Everything distinctive in the ordinary background is
    collected verbatim (never persisted in coverage/artifacts).
    """
    intent = plan.get("intent") if isinstance(plan.get("intent"), dict) else {}
    background = str(intent.get("background") or plan.get("background") or "")
    if not background:
        return []
    ordinary = background
    public_text = " ".join([
        str(plan.get("query_raw") or ""), str(plan.get("topic_raw") or ""),
        str(plan.get("topic_en") or ""), " ".join(str(t) for t in (public_terms or [])),
    ])
    # Reuse the question's own derived terms (glossary + public hints only).
    for term in derive_search_terms({**plan, "intent": {**intent, "background": None}, "background": None}):
        public_text += " " + str(term)
    allowed_latin = {_stem_token(tok) for tok in re.findall(r"[a-z0-9][a-z0-9+#_.-]*", public_text.lower())}
    allowed_cjk = public_text
    spans = []
    for run in re.findall(r"[A-Za-z0-9][A-Za-z0-9._+#-]{3,}", ordinary):
        tokens = re.findall(r"[a-z0-9]+", run.lower())
        if len(run) >= 5 and not any(_stem_token(tok) in allowed_latin for tok in tokens):
            spans.append(run.lower())
    for run in re.findall(r"[\u4e00-\u9fff]{2,}", ordinary):
        if run not in allowed_cjk:
            spans.append(run)
    return sorted(dict.fromkeys(spans), key=len, reverse=True)


def _scrub_private_spans(query, private_spans):
    """Remove any private background span that would otherwise be outbound."""
    text = str(query or "")
    if not text or not private_spans:
        return text
    for span in private_spans:
        if span and span in text.lower():
            text = re.sub(re.escape(span), " ", text, flags=re.IGNORECASE)
    return " ".join(text.split())


_GLOSSARY_KEYS = tuple(sorted(set(_ZH_TO_EN) | set(_CONSTRAINT_SYNONYMS), key=len, reverse=True))
_REQUIREMENT_NOISE_WORDS = tuple(sorted(
    set(_ZH_BOILERPLATE) | set(_LOW_SIGNAL_VERBS) | set(_ZH_CONNECTORS) | {
        "使用", "功能", "能力", "操作", "任务", "进行", "用于", "用来", "以及", "同时", "并且",
        "或者", "一个", "一种", "支持", "需要", "可以", "能够", "实现", "调用", "读取", "处理",
        "运行", "管理", "搜索", "检索", "有哪些", "有什么", "怎么", "如何", "帮我", "找到",
        # Structural particles/classifiers are not capability wording: leaving
        # them as "residual" would turn "合同扫描件" or "照片到本地" into an
        # unverifiable literal-only requirement.
        "件", "到", "按", "里", "上", "中", "下", "内", "外", "时", "前", "后",
        "及", "与", "和", "的", "地", "得", "为", "把", "将", "并", "且", "或",
        "等", "用", "于", "对", "向", "从", "以", "之", "其", "该", "每", "各",
    }, key=len, reverse=True))


def _term_stems(text):
    return {_stem_token(tok) for tok in re.findall(r"[a-z0-9]+", str(text or "").lower()) if tok}


def _glossary_variants(key):
    variants = []

    def add(value):
        value = str(value or "").strip().lower()
        if value and value not in variants:
            variants.append(value)

    for value in _ZH_TO_EN.get(key, ()):
        add(value)
    for value in _CONSTRAINT_SYNONYMS.get(key, ()):
        add(value)
    for value in list(variants):
        for alt in _TERM_VARIANTS.get(value, ()):
            add(alt)
    return variants


def _glossary_key_hits(unit):
    """Find non-overlapping known glossary keys inside one Chinese phrase."""
    text = str(unit or "").lower()
    masked = list(text)
    hits = []
    for key in _GLOSSARY_KEYS:
        if not _has_cjk(key):
            continue
        start = 0
        while True:
            pos = text.find(key, start)
            if pos < 0:
                break
            if all(masked[i] != " " for i in range(pos, pos + len(key))):
                for i in range(pos, pos + len(key)):
                    masked[i] = " "
                hits.append((pos, key))
            start = pos + len(key)
    hits.sort()
    return hits


def _requirement_residual(unit, hits):
    """Return Chinese wording not covered by known glossary keys or noise."""
    masked = list(str(unit or "").lower())
    for pos, key in hits:
        for i in range(pos, pos + len(key)):
            masked[i] = " "
    rem = "".join(masked)
    for noise in _REQUIREMENT_NOISE_WORDS:
        if noise:
            rem = rem.replace(noise, " ")
    rem = re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]+", " ", rem)
    return " ".join(rem.split()).strip()


def _host_term_clusters(host_terms):
    """Group public host phrases that share a content stem (synonym cluster)."""
    terms = []
    for raw in host_terms or []:
        term = " ".join(str(raw or "").split()).strip().lower()
        if term and term not in terms:
            terms.append(term)
    if not terms:
        return []
    stems = [_term_stems(t) if not _has_cjk(t) else {t} for t in terms]
    parent = list(range(len(terms)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j):
        ri, rj = find(i), find(j)
        if ri != rj:
            parent[rj] = ri

    for i in range(len(terms)):
        for j in range(i + 1, len(terms)):
            if stems[i] & stems[j]:
                union(i, j)
    grouped = {}
    for i, term in enumerate(terms):
        grouped.setdefault(find(i), {"terms": [], "stems": set()})
        grouped[find(i)]["terms"].append(term)
        grouped[find(i)]["stems"] |= stems[i]
    return [{"terms": group["terms"], "stems": sorted(group["stems"])}
            for group in grouped.values()]


def _cluster_matches_simple(cluster, simple_profiles):
    for profile in simple_profiles:
        for variant in profile.get("variants") or []:
            if _has_cjk(variant):
                if any(_has_cjk(term) and (variant in term or term in variant)
                       for term in cluster["terms"]):
                    return True
                continue
            vs = _term_stems(variant)
            if not vs:
                continue
            for term in cluster["terms"]:
                if _has_cjk(term):
                    continue
                ts = _term_stems(term)
                if ts and ts == vs:
                    return True
    return False


def build_requirement_profiles(constraints, host_terms=None):
    """Split user requirements into simple and composite capability profiles.

    A simple requirement is covered by any one canonical variant (for example
    ``离线`` -> offline/local).  A composite phrase such as "批量去除照片背景"
    contains a known object ("照片") plus unexplained action/limit wording
    ("批量去除背景").  The object alone must never satisfy it: one continuous
    sentence/evidence unit must show the known concept and every free public
    host-term cluster, or the literal phrase when no public terms exist.
    """
    constraints = [str(item).strip() for item in (constraints or []) if str(item).strip()]
    profiles = []
    simple_profiles = []
    for piece in constraints:
        if piece in _ZH_TO_EN or piece in _CONSTRAINT_SYNONYMS:
            profile = {"label": piece, "kind": "simple",
                       "variants": constraint_variants(piece, host_terms)}
        else:
            hits = _glossary_key_hits(piece)
            residual = _requirement_residual(piece, hits)
            if hits and (residual or len(hits) >= 2):
                concepts = []
                for _, key in hits:
                    variants = _glossary_variants(key)
                    if variants:
                        concepts.append({"key": key, "variants": variants})
                profile = {"label": piece, "kind": "composite", "residual": residual,
                           "concepts": concepts, "term_clusters": [],
                           "requires_same_unit": True,
                           "concepts_complete": not residual}
            else:
                profile = {"label": piece, "kind": "simple",
                           "variants": constraint_variants(piece, host_terms)}
        profiles.append(profile)
        if profile["kind"] == "simple":
            simple_profiles.append(profile)

    composites = [profile for profile in profiles if profile["kind"] == "composite"]
    if composites:
        free_clusters = [cluster for cluster in _host_term_clusters(host_terms)
                         if not _cluster_matches_simple(cluster, simple_profiles)]
        for profile in composites:
            profile["term_clusters"] = [
                {"terms": list(cluster["terms"]), "stems": list(cluster["stems"])}
                for cluster in free_clusters
            ]
    return profiles


def _profile_query_atoms(profile):
    """Return per-variant lists of phrase atoms for one requirement profile."""
    if profile.get("kind") == "simple":
        return [[value] for value in profile.get("variants") or [] if not _has_cjk(value)][:4]
    cluster_atoms = []
    for cluster in profile.get("term_clusters") or []:
        if cluster.get("terms"):
            cluster_atoms.append(cluster["terms"][0])
    concept_variants = []
    for concept in profile.get("concepts") or []:
        values = [value for value in concept.get("variants") or [] if not _has_cjk(value)]
        if values:
            concept_variants.append(values)
    if cluster_atoms:
        if concept_variants:
            limit = max(len(values) for values in concept_variants)
            combos = []
            for index in range(min(limit, 4)):
                picked = [values[min(index, len(values) - 1)] for values in concept_variants]
                combo = cluster_atoms + picked
                if combo not in combos:
                    combos.append(combo)
            return combos
        return [cluster_atoms]
    if profile.get("concepts_complete") and concept_variants:
        limit = max(len(values) for values in concept_variants)
        combos = []
        for index in range(min(limit, 4)):
            picked = [values[min(index, len(values) - 1)] for values in concept_variants]
            if picked not in combos:
                combos.append(picked)
        return combos
    return [[values[0]] for values in concept_variants[:4]]


def _term_groups(terms, *, extra_pieces=None):
    groups = []
    seen = set()
    for term in list(terms or []) + list(extra_pieces or []):
        variants = list(_TERM_VARIANTS.get(term, (term,)))
        for syn in _CONSTRAINT_SYNONYMS.get(term, ()):  # constraint matching aid
            if syn not in variants:
                variants.append(syn)
        if term in _CONSTRAINT_SYNONYMS and term not in variants:
            variants.append(term)
        key = variants[0].lower()
        if key in seen:
            continue
        seen.add(key)
        groups.append({"term": term, "variants": [v.lower() for v in variants]})
    return groups


def _phrase_list(terms):
    groups = _term_groups(terms)
    if len(groups) >= 2:
        return [f"{groups[1]['term']} {groups[0]['term']}",
                f"{groups[0]['term']} {groups[2]['term']}" if len(groups) >= 3 else f"{groups[1]['term']} agents"]
    return [groups[0]["term"]] if groups else []


def plan_discovery_terms(plan):
    """Shared query/evaluation vocabulary for one plan (English + Chinese)."""
    terms = derive_search_terms(plan)
    search_terms = _explicit_search_terms(plan)
    pieces, verbs = [], []
    for source_text in (plan.get("topic_raw") or "", plan.get("query_raw") or ""):
        p2, v2 = chinese_query_parts(source_text)
        for item in p2:
            if item not in pieces:
                pieces.append(item)
        for item in v2:
            if item not in verbs:
                verbs.append(item)
    return {"en_terms": terms, "zh_pieces": pieces, "zh_verbs": verbs,
            "search_terms": search_terms}


def _unit_english_variants(unit, host_terms=None):
    """Return individual ASCII variants for one Chinese/English functional phrase.

    Synonyms from the glossary are returned as separate candidates; they are
    never concatenated into one phrase (no ``"photos images"`` or
    ``"offline local"``).  Composite phrases keep their action/limit wording in
    the query builder through public term clusters instead of collapsing the
    whole requirement to the one known noun.
    """
    unit = str(unit or "").strip().lower()
    if not unit:
        return []
    variants = []

    def add(value):
        value = " ".join(str(value or "").split()).lower()
        if (value and value not in variants and not _has_cjk(value)
                and value not in _GENERIC_EN_TERMS and value not in ("github", "open source")):
            variants.append(value)

    if not _has_cjk(unit):
        add(unit)
        return variants
    if unit in _ZH_TO_EN:
        for value in _ZH_TO_EN[unit]:
            add(value)
        for value in _CONSTRAINT_SYNONYMS.get(unit, ()):
            add(value)
    else:
        hits = _glossary_key_hits(unit)
        residual = _requirement_residual(unit, hits)
        if hits and not residual:
            for _, key in hits:
                for value in _glossary_variants(key):
                    add(value)
        elif hits:
            # Broad recall only: keep individual known-noun variants; the
            # composite requirement itself is verified separately.
            for _, key in hits:
                for value in _glossary_variants(key):
                    add(value)
    return variants


def _query_phrase(value):
    value = " ".join(str(value or "").split())
    if not value:
        return ""
    return f'"{value}"' if " " in value else value


def _join_atoms(atom_groups):
    """Join phrase atoms, quoting multi-word phrases and never merging synonyms."""
    parts = []
    for atoms in atom_groups:
        for atom in atoms or []:
            piece = _query_phrase(atom)
            if piece and piece not in parts:
                parts.append(piece)
    return " ".join(parts)


def _functional_github_queries(pieces, verbs, host_terms=None):
    """Build query strings that keep action, object and limits in play."""
    host_terms = [str(term).strip().lower() for term in (host_terms or []) if str(term).strip()]
    labels = list(pieces) + list(verbs)
    profiles = build_requirement_profiles(labels, host_terms)
    atoms_by_label = {profile["label"]: _profile_query_atoms(profile) for profile in profiles}
    usable = [profile["label"] for profile in profiles if atoms_by_label.get(profile["label"])]
    queries = []

    def add(query):
        query = " ".join(str(query or "").split())
        if query and query not in queries and not re.fullmatch(r"[\u4e00-\u9fff\s]+", query):
            queries.append(query)

    # Chinese primary query retains the user's meaningful original wording.
    primary_units, _broad = _select_zh_query_parts(pieces, verbs)
    if primary_units and any(_has_cjk(unit) for unit in primary_units):
        add(" ".join(primary_units) + " in:name,description,readme")

    # Core queries: selected functional profiles, one alternate wording per
    # profile.  Every atom is a complete phrase, never a synonym pile.
    selected_names = [name for name in primary_units if name in atoms_by_label and atoms_by_label[name]]
    if not selected_names:
        selected_names = usable[:2]
    core_atoms = [atoms_by_label[name] for name in selected_names if name in atoms_by_label]
    if core_atoms:
        for variant_index in (0, 1):
            groups = [atoms[min(variant_index, len(atoms) - 1)] for atoms in core_atoms]
            core = _join_atoms(groups)
            if core:
                add(core + " in:name,description,readme")
    elif host_terms:
        add(_join_atoms([[hint] for hint in host_terms[:4]]) + " in:name,description,readme")

    # Full functional query: every required profile plus any host-provided
    # public phrases actually consumed by retrieval.
    full_groups = []
    for variant_index in (0, 2):
        groups = []
        for profile in profiles:
            atoms = atoms_by_label.get(profile["label"]) or []
            if atoms:
                groups.append(atoms[min(variant_index, len(atoms) - 1)])
        full = _join_atoms(groups)
        if full:
            for hint in host_terms[:4]:
                atom = _query_phrase(hint)
                if atom and atom.lower() not in full.lower():
                    full = (full + " " + atom).strip()
            add(full + " in:name,description,readme")
        if len([q for q in queries if q.endswith("in:name,description,readme")]) >= 4:
            break
    return queries


def _profile_social_phrases(pieces, verbs, host_terms=None):
    """Natural public search phrases for community platforms.

    Host-provided public phrases win.  Otherwise join one canonical variant per
    primary requirement, never a list of synonyms.
    """
    host_terms = [str(term).strip().lower() for term in (host_terms or []) if str(term).strip()]
    if host_terms:
        return list(host_terms[:3])
    profiles = build_requirement_profiles(list(pieces) + list(verbs), [])
    by_label = {profile["label"]: profile for profile in profiles}
    primary_names, _ = _select_zh_query_parts(pieces, verbs)
    atoms = []
    for name in primary_names:
        profile = by_label.get(name)
        if not profile:
            continue
        variants = _profile_query_atoms(profile)
        if variants:
            atoms.extend(variants[0])
    phrase = " ".join(" ".join(atoms).split()[:6]).strip()
    return [phrase] if phrase else []


def build_discovery_queries(plan, *, depth="standard"):
    """Derive per-platform discovery queries; no whole question is hardcoded."""
    parsed = plan_discovery_terms(plan)
    terms = parsed["en_terms"]
    pieces = parsed["zh_pieces"]
    verbs = parsed["zh_verbs"]
    host_terms = parsed.get("search_terms") or []
    research_type = plan.get("research_type") or "projects"
    queries = {}
    gh = []
    relaxed_queries = set()
    if research_type == "projects":
        profiles = build_requirement_profiles(list(pieces) + list(verbs), host_terms)
        if verbs or host_terms or any(profile.get("kind") == "composite" for profile in profiles):
            gh.extend(_functional_github_queries(pieces, verbs, host_terms))
        else:
            zh_only = [p for p in pieces if _cjk_runs(p) and p not in _GENERIC_EN_TERMS]
            if zh_only:
                primary, broad = _select_zh_query_parts(zh_only, verbs)
                if primary:
                    gh.append(" ".join(primary) + " in:name,description,readme")
                if broad and broad != primary:
                    gh.append(" ".join(broad) + " in:name,description,readme")
                    relaxed_queries.add(" ".join(broad) + " in:name,description,readme")
            if len(terms) >= 2:
                main = terms[0]
                for modifier in terms[1:4]:
                    gh.append(f'"{modifier} {main}" in:name,description,readme')
                gh.append(" ".join(terms[:3]) + " in:name,description,readme")
            elif terms:
                gh.append(f'"{terms[0]}" open source in:name,description,readme')
                gh.append(f'{terms[0]} tool in:name,description,readme')
    else:
        t = terms[0] if terms else (pieces[0] if pieces else "")
        if t:
            gh.append(f'"{t}" guide in:name,description,readme')
            gh.append(f"{t} examples best practices in:name,description,readme")
            gh.append(f"awesome {t} in:name,description,readme")
    seq = []
    relaxed_marked = set()
    for q in gh:
        if q not in seq:
            seq.append(q)
            if q in relaxed_queries:
                relaxed_marked.add(q)
    queries["github"] = []
    for q in seq[:4]:
        entry = {"platform": "github", "query": q,
                 "purpose": "repo_search" if research_type == "projects" else "guide_search",
                 "lang": "zh" if _cjk_runs(q) else "en"}
        if q in relaxed_marked:
            entry["relaxed"] = True
        queries["github"].append(entry)
    # Social/community rewrites keep the original-language phrases as well as
    # English hints; they never carry only generic words.
    social_phrases = []
    if pieces:
        primary, _broad = _select_zh_query_parts(pieces, verbs)
        social_phrases.append(" ".join(primary))
    # Explicitly public terms, when present, are valid for community discovery
    # too; ordinary --background never reaches this list.  Without host terms
    # use canonical phrases from the requirement profiles instead of joining
    # unrelated glossary tokens into nonsense such as "hosted self".
    phrases = list(host_terms[:3]) or (
        _profile_social_phrases(pieces, verbs) if research_type == "projects"
        else _phrase_list(terms)) or []
    social_phrases.extend(phrases)
    zh_query = (plan.get("query_raw") or "").strip()
    if phrases or social_phrases:
        first_phrase = phrases[0] if phrases else social_phrases[0]
        queries["x"] = [{"platform": "x", "query": q, "purpose": "social_discovery", "lang": "en"}
                        for q in [f'"{first_phrase}" open source' if phrases else f'"{first_phrase}" 开源',
                                  f'{first_phrase} github' if phrases else f'{first_phrase} github']]
        queries["reddit"] = [{"platform": "reddit", "query": q, "purpose": "social_discovery", "lang": "en"}
                             for q in [f"{first_phrase} open source" if phrases else f"{first_phrase} 开源",
                                       f"{first_phrase} alternatives" if phrases else f"{first_phrase} 对比"]]
        queries["douyin"] = [{"platform": "douyin", "query": zh_query, "purpose": "social_discovery_zh", "lang": "zh"}]
        if pieces:
            queries["douyin"].append({"platform": "douyin", "query": " ".join(_select_zh_query_parts(pieces, verbs)[0]),
                                      "purpose": "social_discovery_zh", "lang": "zh"})
        queries["hackernews"] = [{"platform": "hackernews", "query": first_phrase,
                                  "purpose": "community_discovery", "lang": "en" if phrases else "zh"}]
        queries["arxiv"] = [{"platform": "arxiv", "query": phrases[0] if phrases else zh_query,
                             "purpose": "paper_discovery", "lang": "en"}]
    return queries


def target_platforms(plan):
    """Which sources this run must attempt, honoring explicit user limits."""
    intent = plan.get("intent") or {}
    if intent.get("direct_repo"):
        return ["github"]
    explicit = (intent.get("explicit") or {}).get("sources") or []
    exclusions = [str(x).lower() for x in ((intent.get("explicit") or {}).get("exclusions") or [])]
    research_type = plan.get("research_type") or "projects"
    if explicit:
        candidates = list(explicit)
    elif research_type in DISCOVERY_SOURCE_DEFAULTS:
        candidates = list(DISCOVERY_SOURCE_DEFAULTS[research_type])
    else:
        candidates = ["github", "x", "reddit"]
    filtered = []
    for platform in candidates:
        if any(ex and (ex in platform or platform in ex) for ex in exclusions):
            continue
        if platform not in filtered:
            filtered.append(platform)
    return filtered


# ------------------------------------------------------------------ live backend

class LiveProjectBackend:
    """Free public endpoints: GitHub anonymous REST/raw + existing AIR discovery channels."""

    def __init__(self, run_dir, *, timeout=20.0, github_headers=None):
        self.run_dir = Path(run_dir)
        self.timeout = float(timeout)
        self.cache_path = self.run_dir / "raw_cache.json"
        self._cache = {}
        if self.cache_path.is_file():
            try:
                loaded = json.loads(self.cache_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self._cache = loaded
            except (OSError, ValueError):
                self._cache = {}
        self._github_headers = github_headers or {
            "Accept": "application/vnd.github+json", "User-Agent": "AIR-research/1.0"}
        try:
            self._min_search_interval = float(os.environ.get("AIR_RESEARCH_GITHUB_MIN_INTERVAL_S", "7"))
        except ValueError:
            self._min_search_interval = 7.0
        self._last_search_at = 0.0

    def _save(self):
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(json.dumps(self._cache, ensure_ascii=False), encoding="utf-8")

    def _get(self, url, *, headers=None, timeout=None):
        if url in self._cache:
            cached = self._cache[url]
            if isinstance(cached, dict) and cached.get("__error__"):
                raise RuntimeError(cached["__error__"])
            return cached
        request = urllib.request.Request(url, headers=headers or self._github_headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
                raw = response.read()
                text = raw.decode("utf-8", errors="replace")
                if "application/json" in (response.headers.get("Content-Type") or ""):
                    value = json.loads(text)
                else:
                    value = text
                self._cache[url] = value
                self._save()
                return value
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                pass
            if exc.code == 404:
                raise FileNotFoundError(f"HTTP 404: {url}") from exc
            if exc.code in (403, 429):
                if "/search/" in url and not getattr(self, "_retried_search", False):
                    self._retried_search = True
                    time.sleep(20.0)
                    self._retried_search = False
                    return self._get(url, headers=headers, timeout=timeout)
                raise RuntimeError(f"RATE_LIMITED: HTTP {exc.code} for {url} {body}") from exc
            raise RuntimeError(f"UPSTREAM_BROKEN: HTTP {exc.code} for {url}") from exc
        except Exception as exc:
            raise RuntimeError(f"UPSTREAM_BROKEN: {type(exc).__name__}: {exc}") from exc

    # -- GitHub
    def search_repos(self, query, limit=8):
        wait = self._min_search_interval - (time.monotonic() - self._last_search_at)
        if wait > 0:
            time.sleep(wait)
        self._last_search_at = time.monotonic()
        url = "https://api.github.com/search/repositories?" + urllib.parse.urlencode(
            {"q": query, "per_page": int(limit)})
        payload = self._get(url)
        rows = []
        for row in payload.get("items") or []:
            owner = (row.get("owner") or {}).get("login") or str(row.get("full_name") or "").split("/")[0]
            rows.append({
                "full_name": row.get("full_name"), "url": row.get("html_url") or f"https://github.com/{row.get('full_name')}",
                "description": row.get("description") or "", "stars": row.get("stargazers_count"),
                "forks": row.get("forks_count"), "open_issues": row.get("open_issues_count"),
                "pushed_at": row.get("pushed_at"), "created_at": row.get("created_at"),
                "updated_at": row.get("updated_at"), "language": row.get("language"),
                "topics": row.get("topics") or [], "archived": bool(row.get("archived")),
                "owner": owner, "default_branch": row.get("default_branch") or "main",
                "fork": bool(row.get("fork")), "license": (row.get("license") or {}).get("spdx_id"),
            })
        return rows

    def repo_details(self, full_name):
        payload = self._get(f"https://api.github.com/repos/{full_name}")
        owner = (payload.get("owner") or {}).get("login") or full_name.split("/")[0]
        return {
            "full_name": payload.get("full_name") or full_name, "url": payload.get("html_url"),
            "description": payload.get("description") or "", "stars": payload.get("stargazers_count"),
            "forks": payload.get("forks_count"), "pushed_at": payload.get("pushed_at"),
            "archived": bool(payload.get("archived")), "topics": payload.get("topics") or [],
            "owner": owner, "default_branch": payload.get("default_branch") or "main",
            "license": (payload.get("license") or {}).get("spdx_id"),
        }

    def repo_readme(self, full_name, branch="main"):
        names = ("README.md", "README.MD", "readme.md", "README.rst", "README", "README_zh.md", "README.zh-CN.md")
        for name in names:
            url = f"https://raw.githubusercontent.com/{full_name}/{branch}/{name}"
            try:
                text = self._get(url, headers={"User-Agent": "AIR-research/1.0"})
            except FileNotFoundError:
                continue
            except RuntimeError as exc:
                if "404" in str(exc):
                    continue
                raise
            if isinstance(text, str):
                return {"path": name, "text": text, "url": f"https://github.com/{full_name}/blob/{branch}/{name}"}
        return {"path": None, "text": "", "url": f"https://github.com/{full_name}"}

    def repo_tree(self, full_name, branch="main"):
        url = f"https://api.github.com/repos/{full_name}/git/trees/{branch}?recursive=1"
        payload = self._get(url)
        return [str(entry.get("path")) for entry in payload.get("tree") or [] if entry.get("type") == "blob"]

    def repo_releases(self, full_name, limit=3):
        url = f"https://api.github.com/repos/{full_name}/releases?" + urllib.parse.urlencode({"per_page": int(limit)})
        payload = self._get(url)
        out = []
        for row in payload if isinstance(payload, list) else []:
            out.append({"tag": row.get("tag_name") or "", "name": row.get("name") or "",
                        "body": row.get("body") or "", "published_at": row.get("published_at"),
                        "url": row.get("html_url") or ""})
        return out

    def owner_repos(self, owner, limit=8):
        url = f"https://api.github.com/users/{owner}/repos?" + urllib.parse.urlencode(
            {"per_page": int(limit), "sort": "pushed"})
        payload = self._get(url)
        rows = []
        for row in payload if isinstance(payload, list) else []:
            rows.append({
                "full_name": row.get("full_name"), "url": row.get("html_url"),
                "description": row.get("description") or "", "stars": row.get("stargazers_count"),
                "forks": row.get("forks_count"), "pushed_at": row.get("pushed_at"),
                "topics": row.get("topics") or [], "archived": bool(row.get("archived")),
                "owner": (row.get("owner") or {}).get("login") or owner,
                "default_branch": row.get("default_branch") or "main", "fork": bool(row.get("fork")),
            })
        return rows

    def forks(self, full_name, limit=5):
        url = f"https://api.github.com/repos/{full_name}/forks?" + urllib.parse.urlencode(
            {"per_page": int(limit), "sort": "newest"})
        payload = self._get(url)
        rows = []
        for row in payload if isinstance(payload, list) else []:
            rows.append({
                "full_name": row.get("full_name"), "url": row.get("html_url"),
                "description": row.get("description") or "", "stars": row.get("stargazers_count"),
                "pushed_at": row.get("pushed_at"), "topics": row.get("topics") or [],
                "archived": bool(row.get("archived")), "owner": (row.get("owner") or {}).get("login") or "",
                "default_branch": row.get("default_branch") or "main", "fork": True,
            })
        return rows

    # -- social / supporting channels (existing AIR discovery)
    def search_social(self, platform, query, limit=5):
        if platform == "x":
            from ..discover.x_public import search_x_public
            rows, diagnostics = search_x_public(query, limit=limit)
            return [{"platform": "x", "url": r.get("url") or r.get("tweet_url") or "",
                     "title": r.get("title") or "", "text": r.get("text") or r.get("title") or "",
                     "author": r.get("author") or r.get("handle") or "", "created_at": r.get("created_at"),
                     "read_fields": ["title", "text"] if r.get("text") else ["title"],
                     "diagnostics": diagnostics} for r in rows]
        if platform == "reddit":
            from ..discover.account_search import discover_account_search
            extra = {"sort": "relevance", "time_range": "all"}
            candidates, _dropped, channel = discover_account_search(
                platform, query, limit=limit, extra_params=extra)
            return [{"platform": platform, "url": c.url, "title": c.title, "text": "",
                     "author": c.author, "created_at": c.published_at,
                     "metrics": c.metrics or {}, "channel": channel, "read_fields": ["title"]}
                    for c in candidates]
        if platform == "douyin":
            from ..discover.site_search import discover_douyin
            candidates, _dropped, channel = discover_douyin(query, limit=limit)
            return [{"platform": platform, "url": c.url, "title": c.title, "text": "",
                     "author": c.author, "created_at": c.published_at,
                     "metrics": c.metrics or {}, "channel": channel, "read_fields": ["title"]}
                    for c in candidates]
        if platform == "hackernews":
            from ..discover.hackernews import search_hackernews
            candidates, _dropped, channel = search_hackernews(query, limit=limit)
            return [{"platform": "hackernews", "url": c.url, "title": c.title,
                     "text": c.metrics.get("story_text", "") if isinstance(c.metrics, dict) else "",
                     "author": c.author, "created_at": c.published_at, "metrics": c.metrics or {},
                     "channel": channel, "read_fields": ["title"]} for c in candidates]
        if platform == "arxiv":
            from ..discover.arxiv import search_arxiv
            candidates, _dropped, channel = search_arxiv(query, limit=limit)
            return [{"platform": "arxiv", "url": c.url, "title": c.title, "text": "",
                     "author": c.author, "created_at": c.published_at, "metrics": c.metrics or {},
                     "channel": channel, "read_fields": ["title"]} for c in candidates]
        raise ValueError(f"unsupported discovery platform: {platform}")


# ------------------------------------------------------------------ helpers

def _now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _classify_error(exc):
    if isinstance(exc, BudgetExhausted):
        return "BUDGET_EXHAUSTED", str(exc)
    if isinstance(exc, (ModuleNotFoundError, ImportError)):
        return "NEED_DEPENDENCY", str(exc)[:300]
    if isinstance(exc, FileNotFoundError):
        return "EMPTY_RESULT", str(exc)
    declared = getattr(exc, "error_class", None)
    if declared is not None:
        tag = str(getattr(declared, "value", declared))
        if tag in ("RATE_LIMITED", "NEED_CONFIG", "NEED_CREDENTIAL", "PLATFORM_BLOCKED",
                   "EMPTY_RESULT", "INPUT_ERROR", "UPSTREAM_BROKEN", "BUDGET_EXHAUSTED"):
            return tag, str(exc)[:300]
    text = str(exc)
    if "HTTP 403" in text or "403 Forbidden" in text or "PLATFORM_BLOCKED" in text:
        return "PLATFORM_BLOCKED", "HTTP 403：本次访问被拒（只说明这一次请求，不推断为机房 IP 被封）"
    if "HTTP 429" in text or "RATE_LIMITED" in text:
        return "RATE_LIMITED", "HTTP 429：本次请求限流，可退避后重试：" + text[:180]
    if "login required" in text.lower() or "请先登录" in text or "未登录" in text:
        return "NEED_CREDENTIAL", text[:300]
    for tag in ("RATE_LIMITED", "NEED_CONFIG", "NEED_CREDENTIAL", "PLATFORM_BLOCKED",
                "EMPTY_RESULT", "INPUT_ERROR", "UPSTREAM_BROKEN", "BUDGET_EXHAUSTED"):
        if tag in text:
            return tag, text[:300]
    try:
        classified = classify(exc)
        return str(getattr(classified.error_class, "value", classified.error_class)), str(classified.detail)[:300]
    except Exception:
        return "UPSTREAM_BROKEN", f"{type(exc).__name__}: {text}"[:300]


def _gap_kind(error_class):
    if error_class == "EMPTY_RESULT":
        return "no_results"
    if error_class == "NEED_DEPENDENCY":
        return "missing_dependency"
    if error_class == "NEED_CREDENTIAL":
        return "login_required"
    if error_class == "PLATFORM_BLOCKED":
        return "access_denied"
    if error_class in ("RATE_LIMITED", "BUDGET_EXHAUSTED"):
        return "limit_interrupted"
    if error_class in ("NEED_CONFIG", "NEED_CREDENTIAL", "PLATFORM_BLOCKED"):
        return "source_unavailable"
    return "source_unavailable"


def _canonical_repo(value):
    text = str(value or "").strip().strip("/")
    match = re.match(r"^(?:(?:https?://)?github\.com/)?([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?(?:[/#?].*)?$", text)
    if not match:
        return None
    owner, name = match.group(1), match.group(2)
    if owner.startswith(".") or name.startswith(".") or len(owner) < 1 or len(name) < 1:
        return None
    if owner.lower() in ("search", "topics", "orgs", "users", "login", "marketplace", "sponsors", "apps"):
        return None
    return f"{owner}/{name}".lower()


def _display_repo(key):
    parts = key.split("/", 1)
    return "/".join(parts)


def _extract_repo_refs(text):
    refs = []
    for regex in (_GITHUB_URL_RE, _BACKTICK_REPO_RE, _REPO_CLAUSE_RE):
        for match in regex.finditer(str(text or "")):
            raw = (f"{match.group(1)}/{match.group(2)}" if regex.groups >= 2
                   else match.group(1))
            key = _canonical_repo(raw)
            if key and key not in refs:
                refs.append(key)
    return refs


def _extract_aliases(text, explicit=None):
    aliases = []
    for item in explicit or []:
        value = str(item or "").strip()
        if value and value.lower() not in [a.lower() for a in aliases]:
            aliases.append(value)
    for regex in _ALIAS_RES:
        for match in regex.finditer(str(text or "")):
            value = match.group(1).strip()
            if value.lower() in ("the", "this", "that", "and", "for", "with", "open", "source", "github"):
                continue
            if value.lower() not in [a.lower() for a in aliases]:
                aliases.append(value)
    return aliases[:4]


def _match_terms(text, groups):
    lowered = str(text or "").lower()
    hits = []
    for group in groups:
        if any(variant in lowered for variant in group["variants"]):
            hits.append(group["term"])
    return hits


def _sentence_with(text, variants, limit=240):
    for sentence in re.split(r"(?<=[。！？!?\n])|(?<=\.)\s+", str(text or "")):
        low = sentence.lower()
        if any(v in low for v in variants):
            cleaned = " ".join(sentence.split())
            if len(cleaned) <= limit:
                return cleaned
            return cleaned[:limit - 1] + "…"
    return ""


def _code_files(tree):
    out = []
    for path in tree or []:
        low = str(path).lower()
        if any(low.endswith(ext) for ext in _CODE_EXTENSIONS) and "__pycache__" not in low:
            out.append(str(path))
    return out


def _method_signals(text):
    low = str(text or "").lower()
    signals = {}
    for hint in _METHOD_HINTS:
        count = low.count(hint)
        if count:
            signals[hint] = count
    return signals


def constraint_variants(piece, host_terms=None):
    variants = [piece]
    extra = list(_TERM_VARIANTS.get(piece, ())) + list(_CONSTRAINT_SYNONYMS.get(piece, ()))
    extra.extend(_ZH_TO_EN.get(piece, ()))
    known = piece in _CONSTRAINT_SYNONYMS or piece in _ZH_TO_EN
    if _has_cjk(piece) and not known:
        for zh in sorted(_ZH_TO_EN, key=len, reverse=True):
            if zh in piece:
                extra.extend(_ZH_TO_EN[zh])
        for zh in sorted(_CONSTRAINT_SYNONYMS, key=len, reverse=True):
            if zh in piece:
                extra.extend(_CONSTRAINT_SYNONYMS[zh])
    for value in list(extra):
        extra.extend(_TERM_VARIANTS.get(str(value).lower(), ()))
    if host_terms and _has_cjk(piece) and not any(not _has_cjk(v) for v in variants + extra):
        extra.extend(host_terms)
    for value in extra:
        if value not in variants:
            variants.append(value)
    return variants


_NEGATION_MARKERS = ("不包含", "不支持", "不具备", "不含", "不做", "没有", "无需", "无法",
                     "不提供", "暂不", "尚未", "未提供", "not ", "no ", "without ", "doesn't",
                     "does not", "don't", "cannot ", "can't ", "won't ")
_POST_NEGATION_MARKERS = ("planned", "coming soon", "not yet", "not implemented", "not supported",
                          "future", "todo", "待开发", "计划中", "即将")
_FUTURE_HEADING_TERMS = ("future", "roadmap", "planned", "upcoming", "todo", "coming soon",
                         "未来", "计划", "待办")
_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.+?)\s*$")
_SENTENCE_BREAK_RE = re.compile(r"[。！？；]+|[\n\r]+|[.!?;]+(?=\s|$)")
_MARKDOWN_URL_TARGET_RE = re.compile(r"\((?:https?://|www\.)[^)\s]+\)", re.IGNORECASE)
_BARE_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)


def _strip_future_sections(text):
    """Drop README sections that describe unimplemented roadmap items.

    Capability constraints should be matched against what the project says it
    does now, not against bullets under "Future enhancements" or "Roadmap".
    """
    kept = []
    skip_level = None
    for line in str(text or "").splitlines():
        heading = _HEADING_RE.match(line)
        if heading:
            level = len(heading.group(1))
            title = heading.group(2).lower()
            if skip_level is not None and level <= skip_level:
                skip_level = None
            if any(term in title for term in _FUTURE_HEADING_TERMS):
                skip_level = level
        if skip_level is not None:
            continue
        kept.append(line)
    return "\n".join(kept)


def _variant_present(haystack, variant):
    needle = str(variant or "").lower()
    if not needle:
        return False
    start = 0
    while True:
        pos = haystack.find(needle, start)
        if pos < 0:
            return False
        # Negation applies to the clause/sentence containing the match, not a
        # fixed 10-character window (which missed "does not provide email").
        prefix = haystack[max(0, pos - 220):pos]
        breaks = list(_SENTENCE_BREAK_RE.finditer(prefix))
        if breaks:
            prefix = prefix[breaks[-1].end():]
        window = prefix.lower()
        suffix = haystack[pos + len(needle):pos + len(needle) + 60]
        suffix_break = _SENTENCE_BREAK_RE.search(suffix)
        if suffix_break:
            suffix = suffix[:suffix_break.start()]
        negated = (any(marker in window for marker in _NEGATION_MARKERS)
                   or any(marker in suffix.lower() for marker in _POST_NEGATION_MARKERS))
        if not negated:
            return True
        start = pos + 1


def _quote_units(text):
    """Split source text into sentence units for one-operation checks."""
    raw = re.sub(r"<br\s*/?>", "\n", str(text or ""), flags=re.IGNORECASE)
    # ASCII sentence punctuation only ends a sentence when followed by
    # whitespace/end, so periods inside URLs, paths and decimals do not split
    # one sentence (and its Markdown link) into unrelated fragments.
    parts = _SENTENCE_BREAK_RE.split(raw)
    return [part.strip() for part in parts if part.strip()]


def _strip_url_targets(text):
    """Keep link labels and prose, but do not treat URL slugs as capability text."""
    value = _MARKDOWN_URL_TARGET_RE.sub(" ", str(text or ""))
    return _BARE_URL_RE.sub(" ", value)


def _position_negated(text, start, end):
    low = str(text or "").lower()
    prefix = low[max(0, start - 200):start]
    breaks = list(_SENTENCE_BREAK_RE.finditer(prefix))
    if breaks:
        prefix = prefix[breaks[-1].end():]
    suffix = low[end:end + 60]
    suffix_break = _SENTENCE_BREAK_RE.search(suffix)
    if suffix_break:
        suffix = suffix[:suffix_break.start()]
    return (any(marker in prefix for marker in _NEGATION_MARKERS)
            or any(marker in suffix for marker in _POST_NEGATION_MARKERS))


_BATCH_ALT_RE = re.compile(
    r"\bbulk\b|\ball\b[^.!?。！？\n;；]{0,80}\bat once\b"
    r"|\bmany\b[^.!?。！？\n;；]{0,60}\bat (?:once|a time)\b"
    r"|\bmultiple\s+(?:files?|items?|photos?|images?|pictures?|videos?|documents?)\b",
    re.IGNORECASE,
)


def _batch_alternative(text):
    """Match ordinary English ways of saying "batch" without a literal batch.

    "AI background removal on all your product photos at once" and "bulk
    background removal" express the same quantity as "batch".  Each match is
    still checked for nearby negation.
    """
    for match in _BATCH_ALT_RE.finditer(str(text or "")):
        if not _position_negated(text, match.start(), match.end()):
            return True
    return False


def _term_matches_unit(unit, term):
    """Stem-based whole-phrase match inside one evidence unit, with negation guard."""
    text = str(unit or "").lower()
    term_l = str(term or "").strip().lower()
    if not text or not term_l:
        return False
    if _has_cjk(term_l):
        return _variant_present(text, term_l)
    tokens = [tok for tok in re.findall(r"[a-z0-9]+", term_l) if tok]
    stems = [_stem_token(tok) for tok in tokens]
    if not stems:
        return False
    words = [(match, _stem_token(match.group(0))) for match in re.finditer(r"[a-z0-9]+", text)]
    if not words:
        return False
    for stem in dict.fromkeys(stems):
        if stem == "batch" and _batch_alternative(text):
            continue
        candidates = [match for match, word_stem in words if word_stem == stem]
        if not candidates:
            return False
        if not any(not _position_negated(text, match.start(), match.end()) for match in candidates):
            return False
    return True


def _profile_match_in_quote(quote, profile):
    """Return ``(matched, description)`` for one requirement against one quote.

    Simple requirements accept any canonical variant.  Composite requirements
    must be established by one continuous sentence showing every known concept
    and every free public term cluster together; with no public term clusters
    the literal composite phrase itself is required (a known noun alone is
    never enough).
    """
    text = _strip_url_targets(quote)
    if profile.get("kind") == "simple":
        low = text.lower()
        for variant in profile.get("variants") or []:
            if _variant_present(low, str(variant).lower()):
                return True, str(variant)
        return False, None
    label = str(profile.get("label") or "").lower()
    clusters = profile.get("term_clusters") or []
    concepts = profile.get("concepts") or []
    for unit in _quote_units(text) or [text]:
        low = unit.lower()
        if _has_cjk(label) and label and label in low:
            return True, unit[:200]
        if not clusters and not profile.get("concepts_complete"):
            # The known noun alone is not evidence for a composite phrase.
            continue
        matched_terms = []
        ok = True
        for concept in concepts:
            hit = next((variant for variant in concept.get("variants") or []
                        if _variant_present(low, str(variant).lower())), None)
            if not hit:
                ok = False
                break
            matched_terms.append(hit)
        if not ok:
            continue
        if clusters:
            for cluster in clusters:
                hit = next((term for term in cluster.get("terms") or []
                            if _term_matches_unit(low, term)), None)
                if not hit:
                    ok = False
                    break
                matched_terms.append(hit)
            if ok and matched_terms:
                return True, unit.strip()[:200]
        elif profile.get("concepts_complete") and matched_terms:
            # Every meaningful word is covered by known concepts (for example
            # "合同扫描件" -> contract + scan).  Require all of them together
            # in one evidence unit instead of letting one noun stand in for the
            # whole capability.
            return True, unit.strip()[:200]
    return False, None


def _composite_match_in_text(text, profile):
    """Find the first single evidence unit satisfying a composite profile."""
    for unit in _quote_units(text):
        matched, description = _profile_match_in_quote(unit, profile)
        if matched:
            return description
    return None


def _evaluate_candidate(candidate, groups, research_type, *, now_iso, aliases_ambiguous=False,
                        method_focus=None, constraints=None, direct=False, host_terms=None,
                        requirements=None):
    """Score one candidate from stored readme/tree/release/social evidence."""
    name = candidate.get("full_name") or ""
    desc = candidate.get("description") or ""
    topics = " ".join(candidate.get("topics") or [])
    readme = candidate.get("readme") or ""
    tree = candidate.get("tree")
    releases_text = candidate.get("releases_text") or ""
    social = candidate.get("social_posts") or []
    combined_meta = f"{name} {desc} {topics}"
    haystack_all = "\n".join([name, desc, topics, readme, "\n".join(tree or []), releases_text,
                              " ".join(f"{p.get('title', '')} {p.get('text', '')}" for p in social)]).lower()
    capability_text = _strip_future_sections(haystack_all)
    constraint_checks = []
    missing_constraints = []
    unverified_constraints = []
    if requirements is None and research_type == "projects" and constraints:
        requirements = build_requirement_profiles(constraints, host_terms)
    requirements = requirements or []
    if research_type == "projects" and not direct:
        for profile in requirements:
            piece = profile["label"]
            if profile.get("kind") == "composite":
                matched = _composite_match_in_text(capability_text, profile)
                constraint_checks.append({"constraint": piece, "kind": "composite",
                                          "matched": bool(matched), "matched_variant": matched,
                                          "requires_host_evidence": True})
                if not matched:
                    unverified_constraints.append(piece)
            else:
                matched = next((str(v) for v in profile.get("variants") or []
                                if _variant_present(capability_text, str(v).lower())), None)
                constraint_checks.append({"constraint": piece, "kind": "simple",
                                          "matched": bool(matched), "matched_variant": matched})
                if not matched:
                    missing_constraints.append(piece)
    name_hits = _match_terms(combined_meta, groups)
    readme_hits = _match_terms(readme, groups)
    tree_hits = _match_terms("\n".join(tree or []), groups)
    release_hits = _match_terms(releases_text, groups)
    social_hits = []
    for post in social:
        if _match_terms(f"{post.get('title', '')} {post.get('text', '')}", groups):
            social_hits.append(post.get("evidence_id"))
    code = _code_files(tree)
    tree_known = tree is not None
    doc_only = bool(tree_known and tree and not code) or (tree_known and not tree and not readme)

    if research_type == "methods":
        signals = _method_signals(readme)
        signal_total = sum(signals.values())
        example_hits = sum(v for k, v in signals.items() if k in ("example", "examples", "before", "after",
                                                                   "template", "step", "steps", "示例"))
        boundary_hits = sum(v for k, v in signals.items() if k in ("avoid", "mistake", "constraint",
                                                                    "checklist", "principle"))
        relevance = (0.25 * bool(name_hits) + 0.4 * min(1.0, len(readme_hits) / 2)
                     + 0.15 * min(1.0, len(social_hits)) + 0.2 * min(1.0, signal_total / 6))
        if not name_hits and not readme_hits and not social_hits:
            relevance = 0.0
        implementation_strength = min(1.0, (len(readme_hits) + min(3, example_hits)) / 4)
        has_content = bool(len(readme_hits) >= 1 and signal_total >= 2 and len(readme) >= 400)
        status = "recommended"
        reason = "verified_guide_evidence"
        if relevance < 0.25:
            status, reason = "off_topic", "low_relevance"
        elif not tree_known and not readme:
            status, reason = "needs_verification", "content_unavailable"
        elif not has_content:
            status, reason = "insufficient_content", "guide_without_concrete_methods_or_examples"
        eval_signals = {"method_signals": signals, "example_hits": example_hits,
                        "boundary_hits": boundary_hits, "readme_chars": len(readme)}
    else:
        impl_tree_hits = []
        hint_low = list(_IMPLEMENTATION_HINTS) + [v for g in groups for v in g["variants"]]
        for path in tree or []:
            low = str(path).lower()
            if any(h in low for h in hint_low):
                impl_tree_hits.append(str(path))
        relevance = (0.30 * bool(name_hits) + 0.35 * min(1.0, len(readme_hits) / 2)
                     + 0.15 * min(1.0, len(social_hits)) + 0.10 * bool(tree_hits or impl_tree_hits)
                     + 0.10 * min(1.0, len(release_hits)))
        if not name_hits and not readme_hits and not social_hits:
            relevance = 0.0
        if direct:
            # Explicit repo target: judge implementation on its own evidence,
            # not on keyword overlap with the request sentence.
            relevance = 1.0 if (readme or tree_known) else 0.4
        implementation_strength = min(1.0, (0.5 * bool(readme_hits) + 0.25 * bool(impl_tree_hits or tree_hits)
                                            + 0.25 * bool(code)))
        has_implementation = bool((readme_hits and code) or impl_tree_hits or tree_hits or release_hits
                                  or (direct and code and (readme or releases_text)))
        status, reason = "recommended", "verified_repo_and_implementation"
        if relevance < 0.25:
            status, reason = "off_topic", "low_relevance"
        elif not tree_known:
            status, reason = "needs_verification", "implementation_tree_unavailable"
        elif doc_only:
            status, reason = "concept_only", "no_code_files_in_repo"
        elif not has_implementation:
            status, reason = "concept_only", "name_or_desc_only_without_implementation"
        elif missing_constraints:
            status, reason = "insufficient_content", "missing_required_capability:" + ",".join(missing_constraints)
        elif unverified_constraints:
            status, reason = ("needs_verification",
                              "composite_requirement_requires_evidence:" + ",".join(unverified_constraints))
        elif aliases_ambiguous:
            status, reason = "needs_verification", "alias_ambiguous"
        elif candidate.get("archived"):
            status, reason = "reference_only", "archived_repo"
        eval_signals = {"implementation_tree_hits": impl_tree_hits[:8], "code_file_count": len(code),
                        "readme_chars": len(readme), "readme_hits": readme_hits,
                        "tree_hits": tree_hits, "release_hits": release_hits}

    pushed_at = candidate.get("pushed_at")
    maintenance = 0.5
    if pushed_at:
        try:
            stamp = datetime.fromisoformat(str(pushed_at).replace("Z", "+00:00"))
            age_days = (datetime.fromisoformat(now_iso.replace("Z", "+00:00")) - stamp).days
            maintenance = 1.0 if age_days <= 180 else (0.7 if age_days <= 365 else 0.3)
        except ValueError:
            maintenance = 0.5
    if candidate.get("archived"):
        maintenance = 0.0
    stars = candidate.get("stars")
    stars_aux = 0.0
    if isinstance(stars, (int, float)) and stars > 0:
        stars_aux = min(1.0, math.log10(1 + stars) / 5.0)
    completeness = min(1.0, (len(readme) / 4000.0)) * 0.6 + min(1.0, len(code) / 10.0) * 0.4
    score = 0.5 * relevance + 0.25 * implementation_strength + 0.1 * completeness + 0.1 * maintenance + 0.05 * stars_aux
    if candidate.get("archived"):
        score -= 0.08
    score = round(max(0.0, min(1.0, score)), 4)

    evidence_quotes = []
    for group in groups:
        quote = _sentence_with(readme, group["variants"])
        if quote and quote not in [q["quote"] for q in evidence_quotes]:
            evidence_quotes.append({"quote": quote, "matched_term": group["term"], "source": "readme"})
    if research_type == "methods":
        for hint in ("example", "examples", "before", "after", "step", "steps"):
            quote = _sentence_with(readme, (hint,))
            if quote and quote not in [q["quote"] for q in evidence_quotes]:
                evidence_quotes.append({"quote": quote, "matched_term": hint, "source": "readme"})
                if len(evidence_quotes) >= 5:
                    break
    impl_paths = eval_signals.get("implementation_tree_hits") or (tree_hits and []) or []
    return {
        "repo": name, "url": candidate.get("url") or f"https://github.com/{name}",
        "description": desc, "stars": stars, "forks": candidate.get("forks"),
        "pushed_at": pushed_at, "archived": bool(candidate.get("archived")),
        "license": candidate.get("license"), "language": candidate.get("language"),
        "topics": candidate.get("topics") or [],
        "discovered_via": candidate.get("discovered_via") or [],
        "status": status, "reason": reason, "score": score,
        "relevance": round(relevance, 4), "implementation_strength": round(implementation_strength, 4),
        "maintenance": maintenance, "completeness": round(completeness, 4), "stars_aux": round(stars_aux, 4),
        "evidence_quotes": evidence_quotes, "implementation_paths": impl_paths[:6],
        "code_file_count": len(code), "readme_chars": len(readme),
        "social_evidence_ids": social_hits, "evaluation_signals": eval_signals,
        "constraint_checks": constraint_checks, "missing_constraints": missing_constraints,
        "unverified_constraints": unverified_constraints,
    }


# ------------------------------------------------------------------ engine

class _Budget:
    def __init__(self, total, deadline_s=600.0):
        self.total = int(total)
        self.started = time.monotonic()
        self.deadline_s = float(deadline_s)
        self.ledger = []

    @property
    def used(self):
        return len(self.ledger)

    def exhausted(self):
        return self.used >= self.total or (time.monotonic() - self.started) > self.deadline_s

    def charge(self, kind, platform, label):
        if self.exhausted():
            raise BudgetExhausted("discovery_budget", f"{self.used}/{self.total}")
        entry = {"seq": len(self.ledger) + 1, "kind": kind, "platform": platform,
                 "label": label, "at": _now_iso()}
        self.ledger.append(entry)
        return entry

    def by_platform(self):
        out = {}
        for row in self.ledger:
            out[row["platform"]] = out.get(row["platform"], 0) + 1
        return out

    def by_kind(self):
        out = {}
        for row in self.ledger:
            out[row["kind"]] = out.get(row["kind"], 0) + 1
        return out


def _item(eid, kind, platform, url, title, body, **extra):
    record = {"evidence_id": eid, "kind": kind, "platform": platform, "url": url,
              "title": title, "body": body, "created_at": None, "updated_at": None,
              "meta": {}, "discovered_via": []}
    record.update(extra)
    return record


def _evidence_id_for_social(platform, post):
    basis = str(post.get("url") or post.get("title") or post.get("text") or "")
    digest = hashlib.sha1(basis.encode("utf-8")).hexdigest()[:12]
    return f"social:{platform}:{digest}"


def run_project_discovery(plan, backend, run_dir, *, progress=None, max_requests=None, now=None,
                          history_dir=None):
    """Run B1/B2/B3 discovery; return evidence_pack + evaluation + coverage."""
    run_dir = Path(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    emit = progress or (lambda message: None)
    history_mode = (plan.get("intent") or {}).get("history_mode") or "normal"
    if history_mode == "followup":
        return _run_history_followup(plan, backend, run_dir, history_dir, progress=emit,
                                     now=now, max_requests=max_requests)
    depth = plan.get("depth") or "standard"
    cfg = DISCOVERY_LIMITS.get(depth, DISCOVERY_LIMITS["standard"])
    max_total = int(max_requests or cfg["max_requests"])
    try:
        max_total = min(max_total, int((plan.get("limits") or {}).get("max_total_requests") or max_total))
    except (TypeError, ValueError):
        pass
    budget = _Budget(max_total, deadline_s=float((plan.get("limits") or {}).get("deadline_seconds") or 600.0))
    now_dt = now or datetime.now(timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    research_type = plan.get("research_type") or "projects"
    parsed_terms = plan_discovery_terms(plan)
    terms = parsed_terms["en_terms"]
    zh_pieces = parsed_terms["zh_pieces"]
    zh_verbs = parsed_terms["zh_verbs"]
    search_terms = parsed_terms.get("search_terms") or []
    untranslated_terms = list(plan.get("untranslated_terms") or [])
    groups = _term_groups(terms + zh_verbs + search_terms, extra_pieces=zh_pieces + search_terms)
    constraints = []
    if research_type == "projects":
        preferred_verbs = [verb for verb in zh_verbs if verb not in _LOW_SIGNAL_VERBS]
        selected_verbs = preferred_verbs or list(zh_verbs)
        for item in zh_pieces + selected_verbs:
            if item and item not in constraints and item not in _GENERIC_EN_TERMS:
                constraints.append(item)
    requirements = (build_requirement_profiles(constraints, search_terms)
                    if research_type == "projects" else [])
    background_present = bool((plan.get("intent") or {}).get("background")
                              or plan.get("background"))
    if search_terms:
        query_expansion = {
            "mode": "explicit_search_terms",
            "search_terms_used": list(search_terms),
            "search_terms_source": "explicit_search_terms",
            "private_background_excluded": background_present,
            "untranslated_terms": untranslated_terms,
            "note": "只有 --search-terms 显式传入的公开检索词进入外部查询；--background 只用于本地理解，不参与查询，也不作为硬条件。",
        }
    elif untranslated_terms:
        query_expansion = {
            "mode": "original_phrase_only",
            "search_terms_used": [],
            "search_terms_source": "none",
            "private_background_excluded": background_present,
            "untranslated_terms": untranslated_terms,
            "note": "没有显式公开检索词；保留原中文短语检索，普通 --background 不参与查询，未翻译部分可能降低英文 README 召回。",
        }
    else:
        query_expansion = {
            "mode": "glossary_covered",
            "search_terms_used": [],
            "search_terms_source": "none",
            "private_background_excluded": background_present,
            "untranslated_terms": [],
            "note": "问题词已由通用词表覆盖，查询直接保留目标动作与对象。",
        }
    direct_repo = (plan.get("intent") or {}).get("direct_repo")
    private_spans = _private_background_spans(plan, search_terms)
    guard_redactions = 0

    def _outbound(value):
        nonlocal guard_redactions
        cleaned = _scrub_private_spans(value, private_spans)
        if cleaned != value:
            guard_redactions += 1
        return cleaned

    queries_by_platform = {} if direct_repo else build_discovery_queries(plan, depth=depth)
    for entries in queries_by_platform.values():
        for entry in entries:
            entry["query"] = _outbound(entry.get("query") or "")
    platforms = target_platforms(plan)

    items = []
    by_eid = {}
    candidates = {}
    visits = {"repo": set(), "owner": set(), "social": set(), "query": set()}
    alias_leads = []
    attempts = []
    social_posts = []
    repost_count = 0
    cycle_stops = 0
    pruned = []

    def add_item(record):
        if record["evidence_id"] in by_eid:
            return by_eid[record["evidence_id"]]
        by_eid[record["evidence_id"]] = record
        items.append(record)
        return record

    def add_via(candidate, via):
        if via not in candidate["discovered_via"]:
            candidate["discovered_via"].append(via)

    def add_candidate(full_name, row, via, limit_depth=True):
        key = _canonical_repo(full_name)
        if not key:
            return None, False
        if key in candidates:
            add_via(candidates[key], via)
            return candidates[key], False
        display = row.get("full_name") or full_name
        candidates[key] = {
            "repo_key": key, "full_name": display, "url": row.get("url") or f"https://github.com/{display}",
            "description": row.get("description") or "", "stars": row.get("stars"),
            "forks": row.get("forks"), "pushed_at": row.get("pushed_at"),
            "topics": row.get("topics") or [], "archived": bool(row.get("archived")),
            "owner": row.get("owner") or display.split("/")[0],
            "default_branch": row.get("default_branch") or "main",
            "language": row.get("language"), "license": row.get("license"),
            "discovered_via": [via], "readme": "", "readme_url": "", "readme_path": None,
            "tree": None, "releases": [], "releases_text": "", "social_posts": [],
            "enrich_attempted": False, "tree_error": None, "alias_ambiguous": False,
            "discovery_depth": via.get("depth", 0),
        }
        return candidates[key], True

    # ---------------- round 1: interleaved across platforms (fairness) -------------
    max_queries = max([len(v) for v in queries_by_platform.values()] or [0])
    round1_attempts = []
    new_repos_round1 = []
    new_repos_round2 = []
    round2_attempts = []
    if direct_repo:
        cand, _is_new = add_candidate(direct_repo, {"full_name": direct_repo,
                                                   "url": f"https://github.com/{direct_repo}"},
                                      {"type": "direct", "query": direct_repo, "depth": 0,
                                       "reason": "用户明确指定仓库/项目，直接核实原始来源"})
        if cand:
            new_repos_round1.append(cand["repo_key"])
        direct_attempt = {"round": 1, "platform": "github", "query": f"repo:{direct_repo}",
                          "purpose": "direct_repo_lookup", "status": "ok", "error_class": None,
                          "detail": None, "results": 1, "new_repos": [direct_repo.lower()],
                          "new_independent_projects": 1}
        attempts.append(direct_attempt); round1_attempts.append(direct_attempt)
        emit(f"[research] 直查指定仓库 {direct_repo}（不扩展成全行业调研）")
    if "github" in platforms and not direct_repo and not any(
            q for q in (queries_by_platform.get("github") or [])):
        no_terms = {"round": 1, "platform": "github", "query": "", "purpose": "repo_search",
                    "status": "skipped", "error_class": "INSUFFICIENT_QUERY_TERMS",
                    "detail": "问题里只剩泛词或缺少可用检索词，未发起空泛 GitHub 请求",
                    "results": 0, "new_repos": [], "new_independent_projects": 0}
        attempts.append(no_terms); round1_attempts.append(no_terms)
    for qi in range(max_queries):
        for platform in platforms:
            qlist = queries_by_platform.get(platform) or []
            if qi >= len(qlist):
                continue
            q = qlist[qi]
            if q.get("relaxed"):
                continue  # executed on demand only if the primary query is empty/off-topic
            attempt = {"round": 1, "platform": platform, "query": q["query"], "purpose": q.get("purpose"),
                       "status": "skipped", "error_class": None, "detail": None, "results": 0,
                       "new_repos": [], "new_independent_projects": 0}
            key = (platform, q["query"])
            if key in visits["query"]:
                attempt["status"] = "duplicate_query_skipped"
                attempts.append(attempt); round1_attempts.append(attempt)
                continue
            visits["query"].add(key)
            try:
                budget.charge("query", platform, f"{platform}:{q['query']}")
                if platform == "github":
                    rows = backend.search_repos(q["query"], limit=8)
                    attempt["results"] = len(rows)
                    for row in rows:
                        via = {"type": "search", "platform": "github", "query": q["query"], "depth": 0,
                               "reason": "GitHub 仓库检索命中"}
                        cand, is_new = add_candidate(row.get("full_name"), row, via)
                        if cand and is_new:
                            attempt["new_repos"].append(cand["repo_key"])
                    attempt["status"] = "ok" if rows else "empty"
                else:
                    posts = backend.search_social(platform, q["query"], limit=5)
                    attempt["results"] = len(posts)
                    for post in posts:
                        url = str(post.get("url") or "")
                        canonical = url or f"{platform}:{post.get('title')}"
                        if canonical in visits["social"]:
                            repost_count += 1
                            continue
                        visits["social"].add(canonical)
                        eid = _evidence_id_for_social(platform, post)
                        record = _item(eid, "social_post", platform, url,
                                       str(post.get("title") or "")[:240],
                                       str(post.get("text") or post.get("title") or ""),
                                       created_at=post.get("created_at"),
                                       author=post.get("author") or "",
                                       read_fields=post.get("read_fields") or ["title"],
                                       channel=post.get("channel"), metrics=post.get("metrics") or {},
                                       discovered_via=[{"type": "search", "platform": platform,
                                                        "query": q["query"], "reason": f"{platform} 首轮发现"}])
                        if eid not in by_eid:
                            add_item(record)
                            social_posts.append(record)
                        text_for_refs = f"{record['title']}\n{record['body']}"
                        refs = _extract_repo_refs(text_for_refs)
                        for ref in refs:
                            via = {"type": "social", "platform": platform, "post": url or eid,
                                   "depth": 1, "reason": f"{platform} 帖子提到仓库 {ref}"}
                            cand, is_new = add_candidate(ref, {"full_name": ref}, via, limit_depth=True)
                            if cand:
                                if record not in cand["social_posts"]:
                                    cand["social_posts"].append(record)
                                if is_new:
                                    attempt["new_repos"].append(cand["repo_key"])
                        aliases = _extract_aliases(text_for_refs, post.get("mentions"))
                        for alias in aliases:
                            alias_leads.append({"alias": alias, "platform": platform, "post_url": url,
                                                "evidence_id": eid, "refs": refs})
                    attempt["status"] = "ok" if posts else "empty"
            except Exception as exc:  # noqa: BLE001 - classified and recorded honestly
                err_class, detail = _classify_error(exc)
                attempt["status"] = "error"
                attempt["error_class"] = err_class
                attempt["detail"] = detail
            attempt["new_independent_projects"] = len(attempt["new_repos"])
            new_repos_round1.extend(attempt["new_repos"])
            attempts.append(attempt); round1_attempts.append(attempt)
            emit(f"[research] 发现第1轮 {platform} 「{q['query']}」-> {attempt['status']} 结果 {attempt['results']} 新候选 {len(attempt['new_repos'])}")

    # ---------------- alias resolution via GitHub search (social-only aliases) ----
    alias_notes = []
    for lead in alias_leads:
        alias = lead["alias"]
        if alias.lower() in ("agent", "agents", "github", "prompt", "prompts", "awesome") or len(alias) < 3:
            continue
        if lead["refs"]:
            continue  # already linked through explicit repo ref
        if budget.exhausted():
            alias_notes.append({"alias": alias, "status": "budget_skipped", "post": lead["post_url"]})
            continue
        attempt = {"round": 2, "platform": "github", "query": f'"{alias}" in:name,description,readme',
                   "purpose": "alias_resolution", "status": "skipped", "error_class": None,
                   "detail": None, "results": 0, "new_repos": [], "new_independent_projects": 0}
        attempt["query"] = _outbound(attempt["query"])
        try:
            budget.charge("query", "github", f'github:alias:{alias}')
            rows = backend.search_repos(attempt["query"], limit=5)
            attempt["results"] = len(rows)
            matched = []
            for row in rows:
                via = {"type": "social_alias", "platform": lead["platform"], "post": lead["post_url"],
                       "alias": alias, "depth": 1, "reason": f"社媒别名「{alias}」回查仓库命中"}
                cand, is_new = add_candidate(row.get("full_name"), row, via)
                if cand:
                    matched.append(cand)
                    if is_new:
                        attempt["new_repos"].append(cand["repo_key"])
            for cand in matched:
                if len(matched) > 1:
                    cand["alias_ambiguous"] = True
                post = by_eid.get(lead["evidence_id"])
                if post and post not in cand["social_posts"]:
                    cand["social_posts"].append(post)
                    post.setdefault("linked_repos", [])
                    if cand["repo_key"] not in post["linked_repos"]:
                        post["linked_repos"].append(cand["repo_key"])
            attempt["status"] = "ok" if rows else "empty"
            alias_notes.append({"alias": alias, "status": attempt["status"], "post": lead["post_url"],
                                "matched_repos": [c["repo_key"] for c in matched]})
        except Exception as exc:  # noqa: BLE001
            err_class, detail = _classify_error(exc)
            attempt["status"] = "error"; attempt["error_class"] = err_class; attempt["detail"] = detail
            alias_notes.append({"alias": alias, "status": "error", "error_class": err_class, "post": lead["post_url"]})
        attempt["new_independent_projects"] = len(attempt["new_repos"])
        round2_attempts.append(attempt); attempts.append(attempt)
        emit(f"[research] 别名回查「{alias}」-> {attempt['status']} 新候选 {len(attempt['new_repos'])}")

    # ---------------- enrichment: repo metadata + readme + tree + releases ----------
    def enrich(cand):
        if cand["enrich_attempted"]:
            return
        cand["enrich_attempted"] = True
        repo = cand["full_name"]
        if not cand.get("description") and hasattr(backend, "repo_details"):
            try:
                if not budget.exhausted():
                    budget.charge("read", "github", f"github:repo:{repo}")
                    details = backend.repo_details(repo) or {}
                    for key in ("description", "stars", "forks", "pushed_at", "archived", "topics",
                                "owner", "default_branch", "license"):
                        if details.get(key) not in (None, "", []):
                            cand[key] = details[key]
            except Exception as exc:  # noqa: BLE001
                cand["details_error"] = _classify_error(exc)[0]
        if not budget.exhausted():
            try:
                budget.charge("read", "github", f"github:readme:{repo}")
                readme = backend.repo_readme(repo, cand.get("default_branch") or "main") or {}
                cand["readme"] = str(readme.get("text") or "")
                cand["readme_url"] = readme.get("url") or cand["url"]
                cand["readme_path"] = readme.get("path")
            except Exception as exc:  # noqa: BLE001
                cand["readme_error"] = _classify_error(exc)[0]
        if not budget.exhausted() and hasattr(backend, "repo_tree"):
            try:
                budget.charge("read", "github", f"github:tree:{repo}")
                cand["tree"] = backend.repo_tree(repo, cand.get("default_branch") or "main")
                cand["tree_url"] = f"{cand['url']}/tree/{cand.get('default_branch') or 'main'}"
            except Exception as exc:  # noqa: BLE001
                cand["tree"] = None
                cand["tree_error"] = _classify_error(exc)[0]
        if not budget.exhausted() and hasattr(backend, "repo_releases"):
            try:
                budget.charge("read", "github", f"github:releases:{repo}")
                releases = backend.repo_releases(repo, limit=3) or []
                cand["releases"] = releases
                cand["releases_text"] = "\n".join(
                    f"{r.get('tag', '')} {r.get('name', '')}\n{r.get('body', '')}" for r in releases)
            except Exception as exc:  # noqa: BLE001
                cand["releases_error"] = _classify_error(exc)[0]
        # Evidence items
        meta_body = "\n".join(filter(None, [
            cand.get("description") or "", "Topics: " + ", ".join(cand.get("topics") or []) if cand.get("topics") else "",
            f"Stars: {cand.get('stars')}; Forks: {cand.get('forks')}; Pushed: {cand.get('pushed_at')}; Archived: {cand.get('archived')}",
        ]))
        via = list(cand.get("discovered_via") or [])
        add_item(_item(f"repo:{repo}", "repo_metadata", "github", cand["url"], repo, meta_body,
                       discovered_via=via, meta={"repo": repo, "stars": cand.get("stars"),
                                                  "forks": cand.get("forks"), "pushed_at": cand.get("pushed_at"),
                                                  "archived": cand.get("archived"), "topics": cand.get("topics") or []}))
        if cand.get("readme"):
            add_item(_item(f"readme:{repo}", "repo_readme", "github",
                           cand.get("readme_url") or cand["url"], f"{repo} README",
                           cand["readme"], discovered_via=via, meta={"repo": repo,
                                                                    "path": cand.get("readme_path")}))
        if cand.get("tree") is not None:
            add_item(_item(f"tree:{repo}", "repo_tree", "github",
                           cand.get("tree_url") or cand["url"], f"{repo} file tree",
                           "\n".join(cand["tree"] or []), discovered_via=via, meta={"repo": repo}))
        for index, release in enumerate(cand.get("releases") or []):
            body = f"{release.get('name') or ''}\n{release.get('body') or ''}".strip()
            if not body:
                continue
            add_item(_item(f"release:{repo}:{release.get('tag') or index}", "repo_release", "github",
                           release.get("url") or cand["url"], f"{repo} release {release.get('tag') or ''}",
                           body, created_at=release.get("published_at"), discovered_via=via,
                           meta={"repo": repo, "tag": release.get("tag")}))

    # Enrich initial candidates ordered by a cheap preliminary score, deterministic.
    def preliminary(cand):
        meta_hits = _match_terms(f"{cand['full_name']} {cand.get('description', '')} "
                                 f"{' '.join(cand.get('topics') or [])}", groups)
        social = len(cand.get("social_posts") or [])
        return (-(len(meta_hits) * 2 + social), cand["repo_key"])

    initial_keys = sorted(candidates.keys(), key=lambda k: preliminary(candidates[k]))
    # Reading every search hit (four requests each) starves the deep reads and
    # leaves zero recommendations on a 30-request budget.  Rank by preliminary
    # signal first and reserve budget for the most relevant candidates plus
    # relationship expansion.  Deferred hits stay visible as unverified leads.
    reserve_for_expansion = max(8, 4 * len(platforms))
    initial_cap = max(3, min(12, (budget.total - reserve_for_expansion) // 4))
    for index, key in enumerate(initial_keys):
        if index >= initial_cap:
            candidates[key]["budget_deferred"] = True
            continue
        if budget.exhausted():
            candidates[key]["limit_interrupted"] = True
            continue
        cand = candidates[key]
        # Prune off-topic branches: no preliminary signal and discovered only via owner/link.
        via_types = {v.get("type") for v in cand.get("discovered_via") or []}
        prelim_zero = (not _match_terms(f"{cand['full_name']} {cand.get('description', '')} "
                                        f"{' '.join(cand.get('topics') or [])}", groups)
                       and not cand.get("social_posts"))
        if prelim_zero and via_types and not ({"search", "social", "social_alias"} & via_types):
            pruned.append({"repo": cand["full_name"], "reason": "off_topic_branch_pruned"})
            cand["pruned"] = True
        enrich(cand)

    # ---------------- on-demand relaxed query when primary results are missing/off-topic ----
    def _prelim_quality(cand):
        if not cand.get("enrich_attempted"):
            return 0.0
        meta_hits = _match_terms(f"{cand['full_name']} {cand.get('description', '')} "
                                 f"{' '.join(cand.get('topics') or [])} {cand.get('readme', '')[:6000]}", groups)
        if not meta_hits:
            return 0.0
        hay = "\n".join([cand["full_name"], cand.get("description", ""), cand.get("readme", ""),
                          "\n".join(cand.get("tree") or [])]).lower()
        covered = sum(1 for pc in constraints
                      if any(str(v).lower() in hay for v in constraint_variants(pc, search_terms)))
        ratio = (covered / len(constraints)) if constraints else 1.0
        return len(meta_hits) + ratio

    relaxed_executed = []
    base_quality = max((_prelim_quality(candidates[k]) for k in candidates), default=0.0)
    if not direct_repo and base_quality < 1.5:
        for platform in platforms:
            for q in queries_by_platform.get(platform) or []:
                if not q.get("relaxed") or platform != "github":
                    continue
                attempt = {"round": 2, "platform": "github", "query": q["query"],
                           "purpose": "relaxed_query", "status": "skipped", "error_class": None,
                           "detail": None, "results": 0, "new_repos": [], "new_independent_projects": 0,
                           "reason": "首轮结果为空或偏题，改用更宽的原文短语"}
                if budget.exhausted():
                    attempt["status"] = "error"; attempt["error_class"] = "BUDGET_EXHAUSTED"
                    round2_attempts.append(attempt); attempts.append(attempt)
                    continue
                try:
                    budget.charge("query", "github", f"github:relaxed:{q['query']}")
                    rows = backend.search_repos(q["query"], limit=8)
                    attempt["results"] = len(rows)
                    for row in rows:
                        via = {"type": "search", "platform": "github", "query": q["query"],
                               "relaxed": True, "depth": 0, "reason": "首轮偏题后的放宽检索"}
                        cand, is_new = add_candidate(row.get("full_name"), row, via)
                        if cand and is_new:
                            attempt["new_repos"].append(cand["repo_key"])
                            new_repos_round2.append(cand["repo_key"])
                            if not budget.exhausted():
                                enrich(cand)
                    attempt["status"] = "ok" if rows else "empty"
                except Exception as exc:  # noqa: BLE001
                    err_class, detail = _classify_error(exc)
                    attempt["status"] = "error"; attempt["error_class"] = err_class; attempt["detail"] = detail
                attempt["new_independent_projects"] = len(attempt["new_repos"])
                round2_attempts.append(attempt); attempts.append(attempt)
                relaxed_executed.append(q["query"])
                emit(f"[research] 放宽检索 github 「{q['query']}」-> {attempt['status']} 新候选 {len(attempt['new_repos'])}")
                break  # at most one relaxed query

    # ---------------- graph expansion: owner / README links / substantive forks ----
    seeds = []
    for key in initial_keys:
        cand = candidates[key]
        if cand.get("pruned") or cand.get("limit_interrupted"):
            continue
        prelim_hits = _match_terms(f"{cand['full_name']} {cand.get('description', '')} {cand.get('readme', '')[:4000]}", groups)
        if prelim_hits or cand.get("social_posts"):
            seeds.append(cand)
    seeds.sort(key=lambda c: (-(len(_match_terms(f"{c['full_name']} {c.get('description', '')} {c.get('readme', '')[:4000]}", groups)) + len(c.get("social_posts") or [])), c["repo_key"]))
    core_constraints = [piece for piece in constraints if piece not in _GENERIC_CORE_CONSTRAINTS] or constraints
    min_core_hits = max(1, (len(core_constraints) + 1) // 2) if core_constraints else 0
    eligible_seeds = []
    expansion_skipped = []
    for seed in seeds:
        if not core_constraints:
            eligible_seeds.append(seed)
            continue
        seed_hay = "\n".join([
            seed["full_name"], seed.get("description") or "", " ".join(seed.get("topics") or []),
            seed.get("readme") or "", "\n".join(seed.get("tree") or []),
            seed.get("releases_text") or "",
        ]).lower()
        seed_hay = _strip_future_sections(seed_hay)
        core_hits = []
        for piece in core_constraints:
            matched = next((v for v in constraint_variants(piece, search_terms)
                            if _variant_present(seed_hay, v)), None)
            if matched:
                core_hits.append({"constraint": piece, "matched_variant": matched})
        if len(core_hits) < min_core_hits:
            expansion_skipped.append({"repo": seed["full_name"], "reason": "seed_not_core_function_related",
                                      "core_matches": len(core_hits), "required_core_matches": min_core_hits})
            continue
        seed["_expansion_core_matches"] = core_hits
        eligible_seeds.append(seed)
    expansion_cfg = min(len(eligible_seeds), max(1, cfg["expand_seeds"] * max(1, cfg["read_depth"])))
    accepted_forks = []
    skipped_forks = []
    seen_owner = set()
    expansion_slice = [] if direct_repo else eligible_seeds[:expansion_cfg]
    for seed in expansion_slice:
        if budget.exhausted():
            break
        owner = seed["owner"]
        if owner and owner not in seen_owner and not budget.exhausted() and hasattr(backend, "owner_repos"):
            seen_owner.add(owner)
            try:
                budget.charge("read", "github", f"github:owner:{owner}")
                rows = backend.owner_repos(owner, limit=8) or []
                for row in rows:
                    via = {"type": "owner", "parent": seed["full_name"], "owner": owner, "depth": 1,
                           "reason": f"同一作者 {owner} 的公开仓库"}
                    cand, is_new = add_candidate(row.get("full_name"), row, via)
                    if cand and is_new:
                        new_repos_round2.append(cand["repo_key"])
            except Exception as exc:  # noqa: BLE001
                round2_attempts.append({"round": 2, "platform": "github", "query": f"owner:{owner}",
                                        "purpose": "owner_expansion", "status": "error",
                                        "error_class": _classify_error(exc)[0], "detail": _classify_error(exc)[1],
                                        "results": 0, "new_repos": [], "new_independent_projects": 0})
        # README links to other repos
        for ref in _extract_repo_refs(seed.get("readme") or "")[:5]:
            if ref in candidates:
                continue
            via = {"type": "readme_link", "parent": seed["full_name"], "depth": 1,
                   "reason": f"{seed['full_name']} README 引用 {ref}"}
            cand, is_new = add_candidate(ref, {"full_name": ref}, via)
            if cand and is_new:
                new_repos_round2.append(cand["repo_key"])
        # Fork expansion only when substantively different (description/topics differ).
        if hasattr(backend, "forks") and not budget.exhausted():
            try:
                budget.charge("read", "github", f"github:forks:{seed['full_name']}")
                forks = backend.forks(seed["full_name"], limit=5) or []
                for row in forks:
                    same_desc = (row.get("description") or "") == (seed.get("description") or "")
                    same_topics = (row.get("topics") or []) == (seed.get("topics") or [])
                    if same_desc and same_topics:
                        skipped_forks.append(row.get("full_name"))
                        continue
                    via = {"type": "fork", "parent": seed["full_name"], "depth": 1,
                           "reason": "Fork 的说明或主题与上游实质不同"}
                    cand, is_new = add_candidate(row.get("full_name"), row, via)
                    if cand and is_new:
                        new_repos_round2.append(cand["repo_key"])
                        accepted_forks.append(cand["repo_key"])
            except Exception as exc:  # noqa: BLE001
                round2_attempts.append({"round": 2, "platform": "github", "query": f"forks:{seed['full_name']}",
                                        "purpose": "fork_expansion", "status": "error",
                                        "error_class": _classify_error(exc)[0], "detail": _classify_error(exc)[1],
                                        "results": 0, "new_repos": [], "new_independent_projects": 0})

    # Depth-2 nodes from expansions get one more enrichment round.
    for key in sorted(set(new_repos_round2)):
        cand = candidates.get(key)
        if not cand or cand["enrich_attempted"] or cand.get("pruned"):
            continue
        prelim_hits = _match_terms(f"{cand['full_name']} {cand.get('description', '')} {' '.join(cand.get('topics') or [])}", groups)
        if not prelim_hits and not cand.get("social_posts"):
            pruned.append({"repo": cand["full_name"], "reason": "off_topic_branch_pruned"})
            cand["pruned"] = True
            continue
        if budget.exhausted():
            cand["limit_interrupted"] = True
            continue
        enrich(cand)

    # ---------------- evaluation ----------------
    evaluations = []
    for key in sorted(candidates.keys()):
        cand = candidates[key]
        if not cand.get("enrich_attempted"):
            # never fetched (budget/pruned): keep as needs verification with explicit reason
            if cand.get("pruned"):
                evaluations.append({"repo": cand["full_name"], "repo_key": key, "url": cand["url"],
                                    "status": "off_topic", "reason": "off_topic_branch_pruned",
                                    "score": 0.0, "discovered_via": cand["discovered_via"],
                                    "evidence_quotes": [], "social_evidence_ids": []})
                continue
            if cand.get("budget_deferred"):
                evaluations.append({"repo": cand["full_name"], "repo_key": key, "url": cand["url"],
                                    "status": "needs_verification",
                                    "reason": "search_hit_not_deep_read_due_to_budget_priority",
                                    "score": 0.0, "discovered_via": cand["discovered_via"],
                                    "evidence_quotes": [], "social_evidence_ids": []})
                continue
            evaluations.append({"repo": cand["full_name"], "repo_key": key, "url": cand["url"],
                                "status": "needs_verification", "reason": "limit_interrupted_before_read",
                                "score": 0.0, "discovered_via": cand["discovered_via"],
                                "evidence_quotes": [], "social_evidence_ids": []})
            continue
        evaluation = _evaluate_candidate(cand, groups, research_type, now_iso=now_iso,
                                         aliases_ambiguous=bool(cand.get("alias_ambiguous")),
                                         constraints=([] if direct_repo else constraints),
                                         direct=bool(direct_repo), host_terms=search_terms,
                                         requirements=([] if direct_repo else requirements))
        evaluation["repo_key"] = key
        evaluation["discovered_via"] = cand["discovered_via"]
        evaluation["readme_url"] = cand.get("readme_url") or cand["url"]
        evaluation["tree_url"] = cand.get("tree_url") or cand["url"]
        evaluation["social_evidence_ids"] = [p["evidence_id"] for p in cand.get("social_posts") or []]
        if research_type == "projects" and cand.get("tree_error") and evaluation["status"] == "recommended":
            evaluation["status"], evaluation["reason"] = "needs_verification", "implementation_tree_unavailable"
        if cand.get("limit_interrupted"):
            evaluation["limit_interrupted"] = True
        evaluations.append(evaluation)

    evaluations.sort(key=lambda e: (-float(e.get("score") or 0.0), e["repo_key"]))
    recommended = [e for e in evaluations if e["status"] == "recommended"]
    needs_verification = [e for e in evaluations if e["status"] == "needs_verification"]
    insufficient = [e for e in evaluations if e["status"] in ("concept_only", "reference_only",
                                                              "insufficient_content", "off_topic")]
    # Social alias leads that never resolved into a repo also need verification.
    resolved_aliases = {note["alias"] for note in alias_notes if note.get("matched_repos")}
    for lead in alias_leads:
        if lead["alias"] in resolved_aliases or lead["refs"]:
            continue
        if not any(n["alias"] == lead["alias"] for n in alias_notes):
            needs_verification.append({"repo": None, "name": lead["alias"], "status": "needs_verification",
                                       "reason": "alias_not_resolved", "post": lead["post_url"],
                                       "platform": lead["platform"], "score": 0.0, "evidence_quotes": [],
                                       "social_evidence_ids": [lead["evidence_id"]]})

    # ---------------- gaps / completion / coverage ----------------
    platform_summary = {}
    gaps = []
    for platform in platforms:
        rows = [a for a in attempts if a["platform"] == platform]
        ok = [a for a in rows if a["status"] in ("ok", "empty")]
        errors = [a for a in rows if a["status"] == "error"]
        error_classes = {}
        for row in errors:
            error_classes[row.get("error_class") or "UPSTREAM_BROKEN"] = error_classes.get(row.get("error_class") or "UPSTREAM_BROKEN", 0) + 1
        status = "ok" if any(a["status"] == "ok" for a in rows) else ("empty" if ok else ("error" if errors else "not_run"))
        platform_summary[platform] = {
            "requested": True, "attempted": len(rows), "ok": len([a for a in rows if a["status"] == "ok"]),
            "empty": len([a for a in rows if a["status"] == "empty"]),
            "errors": len(errors), "error_classes": error_classes,
            "results": sum(int(a.get("results") or 0) for a in rows),
            "status": status,
        }
        if errors:
            err_class = rows[-1].get("error_class") if errors else None
            first_err = next((a for a in errors), {})
            gap = {"platform": platform, "kind": _gap_kind(first_err.get("error_class") or "UPSTREAM_BROKEN"),
                   "error_class": first_err.get("error_class"), "detail": first_err.get("detail"),
                   "attempted_queries": len(rows)}
            gaps.append(gap)
        if status == "empty":
            gaps.append({"platform": platform, "kind": "no_results", "error_class": "EMPTY_RESULT",
                         "detail": "该平台本轮查询未返回可用结果", "attempted_queries": len(rows)})
        if any(a.get("error_class") == "INSUFFICIENT_QUERY_TERMS" for a in rows):
            gaps.append({"platform": platform, "kind": "insufficient_query_terms",
                         "error_class": "INSUFFICIENT_QUERY_TERMS",
                         "detail": "问题里只剩泛词或缺少可用主题词，未发起空泛请求",
                         "attempted_queries": len(rows)})

    required_platforms = []
    if not (plan.get("intent") or {}).get("explicit", {}).get("sources"):
        required_platforms = ["github"] if research_type == "projects" else ["github"]
    else:
        required_platforms = [p for p in platforms]
    required_ok = all(platform_summary.get(p, {}).get("status") in ("ok", "empty") for p in required_platforms)
    any_ok = any(info["status"] in ("ok", "empty") for info in platform_summary.values())
    unresolved_high_value = [n for n in needs_verification if n.get("reason") in ("alias_not_resolved", "alias_ambiguous")]
    untracked = [p for p in recommended if p.get("limit_interrupted")]
    complete = bool(required_ok and recommended and not gaps and not unresolved_high_value and not any(
        gap.get("platform") == "github" and gap.get("kind") in ("source_unavailable", "limit_interrupted",
                                                                "insufficient_query_terms") for gap in gaps))
    if not any_ok:
        status = "failed"
    elif complete and not gaps:
        status = "完整通过"
    else:
        status = "部分完成"

    def round_record(round_no, rows, new_repos, extra=None):
        record = {
            "round": round_no,
            "queries": rows,
            "sources_attempted": sorted({r["platform"] for r in rows}),
            "new_independent_projects": sorted(set(new_repos)),
            "new_independent_count": len(set(new_repos)),
            "completed_by_platform": platform_summary,
            "counterexamples_and_rejections": [{"repo": e.get("repo"), "reason": e.get("reason")}
                                               for e in insufficient if e.get("status") in ("concept_only", "off_topic")],
            "open_questions": list((plan.get("intent") or {}).get("open_questions") or []),
            "next_steps": [],
        }
        if extra:
            record.update(extra)
        return record

    round1 = round_record(1, round1_attempts, new_repos_round1, extra={
        "social_posts_parsed": len(social_posts),
        "social_reposts_deduplicated": repost_count,
        "alias_leads": [{"alias": a["alias"], "platform": a["platform"], "post": a["post_url"]} for a in alias_leads],
        "note": "首轮先保证每个目标来源都尝试，再进入别名回查与关系扩展；返回顺序不影响计数。",
    })
    round2_rows = round2_attempts + [
        {"round": 2, "platform": "github", "query": f"expand:{seed['full_name']}",
         "purpose": "relationship_expansion", "status": "ok", "results": 0, "new_repos": [], "new_independent_projects": 0}
        for seed in eligible_seeds[:expansion_cfg]
    ]
    round2 = round_record(2, round2_rows, new_repos_round2, extra={
        "owner_nodes_expanded": sorted(seen_owner),
        "readme_link_new_repos": sorted({k for k in new_repos_round2
                                         if any(v.get("type") == "readme_link" for v in candidates[k]["discovered_via"])}),
        "substantive_forks_accepted": accepted_forks,
        "identical_forks_skipped": skipped_forks,
        "cycles_or_duplicates_stopped": cycle_stops + repost_count,
        "pruned_branches": pruned,
        "expansion_skipped": expansion_skipped,
    })
    # Track substantive differences among recommended candidates (mechanism comparison input).
    method_signatures = {}
    for ev in recommended:
        texts = []
        for quote in ev.get("evidence_quotes") or []:
            texts.append(quote.get("quote", ""))
        sig_tokens = sorted({t for t in re.findall(r"[a-z][a-z0-9_-]{4,}", " ".join(texts).lower())
                             if t not in {"about", "which", "their", "there", "these", "those", "using", "agent"}})[:8]
        ev["mechanism_signature"] = sig_tokens
        method_signatures[ev["repo_key"]] = sig_tokens
    round2["conclusion_changes"] = []
    round2["counterexamples"] = [
        {"repo": e.get("repo"), "reason": e.get("reason"), "stars": e.get("stars")}
        for e in insufficient if e.get("status") == "concept_only"
    ]
    round2["open_questions"] = [n.get("repo") or n.get("name") for n in needs_verification]
    round2["next_steps"] = ([f"人工核实：{n.get('repo') or n.get('name')}（{n.get('reason')}）" for n in needs_verification[:5]]
                            + ([f"补跑受阻来源：{g['platform']}（{g['kind']}）" for g in gaps] if gaps else []))

    recall = {
        "candidate_pool": len(evaluations),
        "recommended_count": len(recommended),
        "needs_verification_count": len(needs_verification),
        "insufficient_count": len(insufficient),
        "discovery_paths": {},
        "recommended_low_star": [e["repo"] for e in recommended
                                 if isinstance(e.get("stars"), (int, float)) and e["stars"] <= 10],
        "recommended_by_social": [e["repo"] for e in recommended if e.get("social_evidence_ids")],
        "rejected_high_star_mismatch": [{"repo": e["repo"], "stars": e.get("stars"), "reason": e.get("reason")}
                                        for e in insufficient
                                        if isinstance(e.get("stars"), (int, float)) and e["stars"] >= 1000],
        "concept_only": [e["repo"] for e in insufficient if e.get("status") == "concept_only"],
        "social_posts_parsed": len(social_posts),
        "social_reposts_deduplicated": repost_count,
        "cycles_stopped": cycle_stops,
        "pruned_branches": len(pruned),
        "alias_leads": alias_notes,
        "hard_constraints": constraints,
        "unverified_composite_requirements": [
            {"repo": e["repo"], "requirements": e.get("unverified_constraints")}
            for e in evaluations if e.get("unverified_constraints")
        ],
        "query_expansion": query_expansion,
        "expansion_skipped": expansion_skipped,
        "missing_constraint_rejections": [{"repo": e["repo"], "stars": e.get("stars"),
                                            "missing": e.get("missing_constraints")}
                                           for e in insufficient if e.get("missing_constraints")],
        "relaxed_queries_executed": relaxed_executed,
        "missed_reasons": [],
    }
    for ev in evaluations:
        for via in ev.get("discovered_via") or []:
            key = via.get("type") or "unknown"
            recall["discovery_paths"][key] = recall["discovery_paths"].get(key, 0) + 1
    if gaps:
        for gap in gaps:
            recall["missed_reasons"].append(f"{gap['platform']}: {gap['kind']} ({gap.get('error_class')})")
    if not recommended:
        recall["missed_reasons"].append("没有任何候选同时通过主题相关性与实现/内容证据门槛")

    coverage = {
        "schema": "air.research.coverage.v1",
        "research_type": research_type,
        "history": {"mode": history_mode, "history_dir": str(history_dir) if history_dir else None,
                    "previous_run_used_as_seed": False,
                    "note": ("重新全面调研：旧候选不圈定本次范围" if history_mode == "fresh_full"
                             else "本次为独立新调研，不使用旧候选")},
        "direct_repo": direct_repo,
        "query_terms": {"english": terms, "chinese_pieces": zh_pieces, "chinese_verbs": zh_verbs,
                        "search_terms": search_terms, "untranslated_terms": untranslated_terms},
        "query_expansion": query_expansion,
        "outbound_query_guard": {"private_background_detected": bool(private_spans),
                                 "outbound_redactions": guard_redactions},
        "hard_constraints": constraints,
        "requirements": requirements,
        "relaxed_queries_executed": relaxed_executed,
        "target_platforms": platforms,
        "required_platforms": required_platforms,
        "platforms": platform_summary,
        "rounds": [round1, round2],
        "gaps": gaps,
        "needs_verification": [{"name": n.get("repo") or n.get("name"), "reason": n.get("reason"),
                                "post": n.get("post")} for n in needs_verification],
        "completion": {
            "status": status, "complete": bool(complete), "required_sources_ok": required_ok,
            "all_sources_ok": all(v["status"] in ("ok", "empty") for v in platform_summary.values()),
            "has_recommendation": bool(recommended),
            "requirement_evidence_pending": bool(any(e.get("unverified_constraints")
                                                    for e in evaluations)),
            "untracked_high_value_leads": unresolved_high_value,
            "criteria": ["必要来源已尝试且主来源可用（github）", "至少一个条目通过类型化证据校验",
                         "无高价值未追踪线索（别名歧义已记录待核实）",
                         "每个必要条件及组合操作都有同一连续原文依据",
                         "受阻来源按缺口分类并保留续跑入口"],
        },
    }

    evidence_pack = {
        "schema": "air.research.evidence.v2", "run_id": plan.get("run_id"),
        "query": plan.get("query_raw"), "research_type": research_type,
        "window": plan.get("window"), "plan": plan,
        "items": items, "uncertain": [], "undated": [], "excluded": [],
        "coverage": coverage,
    }
    budget_payload = {
        "used_total": budget.used, "remaining_total": max(0, budget.total - budget.used),
        "ledger": budget.ledger, "by_kind": budget.by_kind(), "by_platform": budget.by_platform(),
        "elapsed_s": round(time.monotonic() - budget.started, 3),
        "limits": {"max_requests": budget.total, "depth": depth},
    }
    result = {
        "evidence_pack": evidence_pack, "evaluations": evaluations,
        "recommended": recommended, "needs_verification": needs_verification,
        "insufficient": insufficient, "recall": recall, "coverage": coverage,
        "budget": budget_payload, "rounds": [round1, round2],
        "budget_exhausted": budget.exhausted(),
    }
    return result


# ------------------------------------------------------------------ history reuse

_HISTORY_IMPORTANT_MARKERS = (
    "remove", "removed", "delete", "deleted", "drop", "dropped", "breaking", "deprecate",
    "deprecated", "rename", "renamed", "replace", "replaced", "migrate", "migration",
    "dependency", "dependencies", "requires", "requirement", "breaking change", "no longer",
    "移除", "删除", "废弃", "破坏性", "不兼容", "依赖", "改为", "不再", "升级要求", "行为变化",
)
_EPS = 1e-9


def _sha256_text(text):
    return hashlib.sha256(str(text or "").encode("utf-8")).hexdigest()


def _split_sentences(text):
    parts = re.split(r"(?<=[。！？!?\n])|(?<=\.)\s+", str(text or ""))
    out = []
    for part in parts:
        cleaned = " ".join(part.split())
        if cleaned:
            out.append(cleaned)
    return out


def _diff_sentences(old_text, new_text):
    old_sentences = _split_sentences(old_text)
    new_sentences = _split_sentences(new_text)
    old_set, new_set = set(old_sentences), set(new_sentences)
    added = [s for s in new_sentences if s not in old_set]
    removed = [s for s in old_sentences if s not in new_set]
    return added, removed


def _important_changes(old_text, new_text):
    added, removed = _diff_sentences(old_text, new_text)
    important = []
    for kind, sentences, source in (("added", added, new_text), ("removed", removed, old_text)):
        for sentence in sentences:
            low = sentence.lower()
            matched = [m for m in _HISTORY_IMPORTANT_MARKERS if m in low]
            if not matched:
                continue
            pos = str(source).find(sentence)
            context = str(source)[max(0, pos - 120):pos + len(sentence) + 120] if pos >= 0 else sentence
            important.append({"change": kind, "markers": matched, "sentence": sentence,
                              "context": " ".join(context.split())})
    return important, added, removed


def load_history_snapshot(history_dir):
    """Read a previous discovery run read-only; return baseline + per-repo material."""
    if not history_dir:
        return {"baseline_ok": False, "reasons": ["没有提供历史运行目录（--history），无法确认同一项目、历史时间和材料完整性"],
                "repos": [], "previous_time": None, "history_dir": None}
    run_dir = Path(history_dir)
    reasons = []
    if not run_dir.is_dir():
        return {"baseline_ok": False, "reasons": [f"历史目录不存在或不可读：{run_dir}"],
                "repos": [], "previous_time": None, "history_dir": str(run_dir)}

    def load(name, default=None):
        path = run_dir / name
        if not path.is_file():
            return default
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default

    manifest = load("manifest.json") or {}
    plan = load("plan.json") or {}
    evidence = load("evidence.json") or {}
    ranking = load("ranking.json") or {}
    evaluation = load("evaluation.json") or {}
    prev_research_type = plan.get("research_type") or evidence.get("research_type") or manifest.get("research_type")
    items = {it.get("evidence_id"): it for it in evidence.get("items") or [] if isinstance(it, dict)}
    eval_by_repo = {e.get("repo"): e for e in evaluation.get("evaluations") or [] if isinstance(e, dict)}
    if prev_research_type not in (None, "projects"):
        reasons.append(f"历史运行类型是 {prev_research_type}，不是项目调研")
    recs = ranking.get("recommendations")
    if not isinstance(recs, list) or not recs:
        if isinstance(ranking.get("projects"), list):
            recs = ranking["projects"]
        else:
            recs = [{"repo": e.get("repo"), "url": e.get("url")} for e in eval_by_repo.values()
                    if e.get("status") == "recommended"]
    repos = []
    for rec in recs or []:
        if not isinstance(rec, dict):
            continue
        repo_value = rec.get("repo") or rec.get("full_name")
        key = _canonical_repo(repo_value)
        if not key:
            continue
        display = rec.get("repo") or _display_repo(key)
        readme_item = items.get(f"readme:{display}") or items.get(f"readme:{key}") or {}
        tree_item = items.get(f"tree:{display}") or items.get(f"tree:{key}") or {}
        release_items = [it for eid, it in items.items()
                         if isinstance(eid, str) and (eid.startswith(f"release:{display}:") or eid.startswith(f"release:{key}:"))]
        releases_text = "\n".join(sorted(it.get("body") or "" for it in release_items))
        readme_text = str(readme_item.get("body") or "")
        tree_text = str(tree_item.get("body") or "")
        prev_eval = eval_by_repo.get(display) or eval_by_repo.get(repo_value) or {}
        repos.append({
            "repo": display, "repo_key": key, "url": rec.get("url") or f"https://github.com/{display}",
            "name": rec.get("name") or display,
            "readme": readme_text, "tree": tree_text, "releases_text": releases_text,
            "hashes": {"readme": _sha256_text(readme_text), "tree": _sha256_text(tree_text),
                       "releases": _sha256_text(releases_text)},
            "evaluation": prev_eval,
            "material_complete": bool(readme_text and tree_text),
        })
    previous_time = (manifest.get("finished_at") or manifest.get("generated_at")
                     or manifest.get("checked_at") or (plan.get("window") or {}).get("end_utc"))
    if previous_time is None and (run_dir / "ranking.json").is_file():
        previous_time = datetime.fromtimestamp((run_dir / "ranking.json").stat().st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not repos:
        reasons.append("历史运行里没有可对照的已推荐项目（缺少 ranking.json / evaluation.json 或推荐列表为空）")
    incomplete = [r["repo"] for r in repos if not r["material_complete"]]
    if incomplete:
        reasons.append("历史材料不完整（缺少 README 或目录证据）：" + "、".join(incomplete))
    return {"baseline_ok": not reasons, "reasons": reasons, "repos": repos,
            "previous_time": previous_time, "history_dir": str(run_dir),
            "research_type": prev_research_type}


def _run_history_followup(plan, backend, run_dir, history_dir, *, progress=None, now=None,
                          max_requests=None):
    """Answer "上次那几个项目更新了什么": verify baseline, recheck now, reuse unchanged."""
    emit = progress or (lambda message: None)
    run_dir = Path(run_dir)
    depth = plan.get("depth") or "standard"
    cfg = DISCOVERY_LIMITS.get(depth, DISCOVERY_LIMITS["standard"])
    max_total = int(max_requests or cfg["max_requests"])
    budget = _Budget(max_total, deadline_s=float((plan.get("limits") or {}).get("deadline_seconds") or 600.0))
    now_dt = now or datetime.now(timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=timezone.utc)
    now_iso = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    parsed_terms = plan_discovery_terms(plan)
    groups = _term_groups(parsed_terms["en_terms"] + parsed_terms["zh_verbs"],
                          extra_pieces=parsed_terms["zh_pieces"])
    snapshot = load_history_snapshot(history_dir)
    items, by_eid, attempts, evaluations = [], {}, [], []
    history_repos = []
    round1_queries = []
    gaps, needs, insufficient = [], [], []

    if not snapshot["baseline_ok"]:
        for reason in snapshot["reasons"]:
            gaps.append({"platform": "history", "kind": "baseline_insufficient",
                         "error_class": "BASELINE_INSUFFICIENT", "detail": reason})
        history = {"schema": "air.research.history_diff.v1", "mode": "followup",
                   "baseline_ok": False, "reasons": snapshot["reasons"],
                   "history_dir": snapshot.get("history_dir"), "previous_time": snapshot.get("previous_time"),
                   "repos": [], "summary": {"unchanged": 0, "changed": 0, "missing": 0,
                                            "check_failed": 0, "important_changes": 0},
                   "reuse": {"reused_unchanged": 0, "reused_components": 0}}
    else:
        for prev in snapshot["repos"]:
            display = prev["repo"]
            key = prev["repo_key"]
            entry = {"repo": display, "url": prev["url"], "previous_time": snapshot["previous_time"],
                     "status": "unchanged", "reused_unchanged": False, "reused_components": [],
                     "changed_fields": [], "added_sentences": [], "removed_sentences": [],
                     "important_changes": [], "conclusion_changed": False}
            attempt = {"round": 1, "platform": "github", "query": f"recheck:{display}",
                       "purpose": "history_current_check", "status": "ok", "error_class": None,
                       "detail": None, "results": 1, "new_repos": [], "new_independent_projects": 0}
            details = None
            check_error = None
            if budget.exhausted():
                check_error = ("BUDGET_EXHAUSTED", "预算在核对当前状态前用尽")
            elif hasattr(backend, "repo_details"):
                try:
                    budget.charge("read", "github", f"github:details:{display}")
                    details = backend.repo_details(display)
                except Exception as exc:  # noqa: BLE001
                    cls, detail = _classify_error(exc)
                    if isinstance(exc, (FileNotFoundError, KeyError)) or "404" in detail or "not found" in detail.lower():
                        check_error = ("DELETED", f"当前核对时仓库不存在或不可访问：{detail}")
                    else:
                        check_error = (cls, detail)
            if check_error and check_error[0] == "DELETED":
                attempt["status"] = "missing"
                attempt["detail"] = check_error[1]
                entry.update({"status": "missing", "deleted": True, "check_detail": check_error[1]})
                history_repos.append(entry)
                attempts.append(attempt); round1_queries.append(attempt)
                insufficient.append({"repo": display, "repo_key": key, "status": "insufficient",
                                     "reason": "repo_missing_at_current_check", "score": 0.0,
                                     "stars": prev.get("evaluation", {}).get("stars"),
                                     "evidence_quotes": [], "missing_constraints": []})
                gaps.append({"platform": "history", "kind": "project_missing", "error_class": "DELETED",
                             "detail": f"{display} 在上次推荐里，但当前核对时已不存在"})
                emit(f"[research] 历史对照 {display} -> 已不存在")
                continue
            if check_error:
                attempt["status"] = "error"
                attempt["error_class"], attempt["detail"] = check_error
                entry.update({"status": "check_failed", "check_detail": check_error[1]})
                history_repos.append(entry)
                attempts.append(attempt); round1_queries.append(attempt)
                needs.append({"repo": display, "repo_key": key, "status": "needs_verification",
                              "reason": "current_state_unverified:" + check_error[0], "score": 0.0,
                              "evidence_quotes": [], "missing_constraints": []})
                gaps.append({"platform": "history", "kind": _gap_kind(check_error[0]),
                             "error_class": check_error[0], "detail": check_error[1]})
                emit(f"[research] 历史对照 {display} -> 核对失败 {check_error[0]}")
                continue
            details = details or {}
            branch = details.get("default_branch") or "main"
            cur = {"full_name": details.get("full_name") or display,
                   "url": details.get("url") or prev["url"],
                   "description": details.get("description") or "",
                   "stars": details.get("stars"), "forks": details.get("forks"),
                   "pushed_at": details.get("pushed_at"), "topics": details.get("topics") or [],
                   "archived": bool(details.get("archived")), "owner": details.get("owner") or display.split("/")[0],
                   "default_branch": branch, "license": details.get("license"), "language": details.get("language"),
                   "readme": "", "tree": None, "releases": [], "releases_text": "",
                   "social_posts": [], "discovered_via": [{"type": "history", "query": display,
                                                           "reason": f"上次推荐项目的当前状态核对（基线 {snapshot['previous_time']}）"}]}
            try:
                if not budget.exhausted():
                    budget.charge("read", "github", f"github:readme:{display}")
                    readme = backend.repo_readme(display, branch) or {}
                    cur["readme"] = str(readme.get("text") or "")
                    cur["readme_url"] = readme.get("url") or cur["url"]
                    cur["readme_path"] = readme.get("path")
                if not budget.exhausted() and hasattr(backend, "repo_tree"):
                    budget.charge("read", "github", f"github:tree:{display}")
                    cur["tree"] = backend.repo_tree(display, branch)
                    cur["tree_url"] = f"{cur['url']}/tree/{branch}"
                if not budget.exhausted() and hasattr(backend, "repo_releases"):
                    budget.charge("read", "github", f"github:releases:{display}")
                    cur["releases"] = backend.repo_releases(display, limit=5) or []
                    cur["releases_text"] = "\n".join(
                        f"{r.get('tag', '')} {r.get('name', '')}\n{r.get('body', '')}" for r in cur["releases"])
            except Exception as exc:  # noqa: BLE001
                cls, detail = _classify_error(exc)
                attempt["status"] = "error"; attempt["error_class"] = cls; attempt["detail"] = detail
                entry.update({"status": "check_failed", "check_detail": detail})
                history_repos.append(entry); attempts.append(attempt); round1_queries.append(attempt)
                gaps.append({"platform": "history", "kind": _gap_kind(cls), "error_class": cls, "detail": detail})
                needs.append({"repo": display, "repo_key": key, "status": "needs_verification",
                              "reason": "current_state_unverified:" + cls, "score": 0.0,
                              "evidence_quotes": [], "missing_constraints": []})
                continue

            cur_tree_text = "\n".join(cur.get("tree") or [])
            cur_hashes = {"readme": _sha256_text(cur.get("readme") or ""),
                          "tree": _sha256_text(cur_tree_text),
                          "releases": _sha256_text(cur.get("releases_text") or "")}
            changed = [field for field in ("readme", "tree", "releases") if cur_hashes[field] != prev["hashes"][field]]
            metadata_changes = []
            prev_eval = prev.get("evaluation") or {}
            for field in ("description", "archived", "pushed_at"):
                old_value = prev_eval.get(field)
                new_value = cur.get(field)
                if old_value is not None and old_value != new_value:
                    metadata_changes.append(field)
            if cur.get("stars") != prev_eval.get("stars") and prev_eval.get("stars") is not None:
                metadata_changes.append("stars")
            important, added, removed = _important_changes(prev["readme"], cur.get("readme") or "")
            rel_important, rel_added, rel_removed = _important_changes(prev["releases_text"], cur.get("releases_text") or "")
            important.extend({"source": "releases", **item} for item in rel_important)
            entry["changed_fields"] = changed + metadata_changes
            entry["added_sentences"] = (added + rel_added)[:20]
            entry["removed_sentences"] = (removed + rel_removed)[:20]
            entry["important_changes"] = important
            entry["previous"] = {"stars": prev_eval.get("stars"), "pushed_at": prev_eval.get("pushed_at"),
                                 "status": prev_eval.get("status"), "score": prev_eval.get("score"),
                                 "readme_hash": prev["hashes"]["readme"], "tree_hash": prev["hashes"]["tree"],
                                 "releases_hash": prev["hashes"]["releases"]}
            entry["current"] = {"stars": cur.get("stars"), "pushed_at": cur.get("pushed_at"),
                                "readme_hash": cur_hashes["readme"], "tree_hash": cur_hashes["tree"],
                                "releases_hash": cur_hashes["releases"],
                                "latest_release": (cur.get("releases") or [{}])[0].get("tag") if cur.get("releases") else None}

            # Add current evidence items for this repo.
            meta_body = "\n".join(filter(None, [
                cur.get("description") or "",
                "Topics: " + ", ".join(cur.get("topics") or []) if cur.get("topics") else "",
                f"Stars: {cur.get('stars')}; Forks: {cur.get('forks')}; Pushed: {cur.get('pushed_at')}; Archived: {cur.get('archived')}",
            ]))
            def add_cur_item(record):
                if record["evidence_id"] not in by_eid:
                    by_eid[record["evidence_id"]] = record
                    items.append(record)
            add_cur_item(_item(f"repo:{display}", "repo_metadata", "github", cur["url"], display, meta_body,
                               discovered_via=cur["discovered_via"], meta={"repo": display, "stars": cur.get("stars")}))
            if cur.get("readme"):
                add_cur_item(_item(f"readme:{display}", "repo_readme", "github", cur.get("readme_url") or cur["url"],
                                   f"{display} README", cur["readme"], discovered_via=cur["discovered_via"],
                                   meta={"repo": display, "path": cur.get("readme_path")}))
            if cur.get("tree") is not None:
                add_cur_item(_item(f"tree:{display}", "repo_tree", "github", cur.get("tree_url") or cur["url"],
                                   f"{display} file tree", cur_tree_text, discovered_via=cur["discovered_via"],
                                   meta={"repo": display}))
            for idx, release in enumerate(cur.get("releases") or []):
                body = f"{release.get('name') or ''}\n{release.get('body') or ''}".strip()
                if body:
                    add_cur_item(_item(f"release:{display}:{release.get('tag') or idx}", "repo_release", "github",
                                       release.get("url") or cur["url"], f"{display} release {release.get('tag') or ''}",
                                       body, created_at=release.get("published_at"), discovered_via=cur["discovered_via"],
                                       meta={"repo": display, "tag": release.get("tag")}))

            # Stars/pushed_at can be refreshed in place. Archived, description
            # or any material change alters the recommendation basis, so those
            # candidates are re-evaluated instead of reusing stale conclusions.
            substantive_meta = [m for m in metadata_changes if m not in ("stars", "pushed_at")]
            unchanged_core = not ({"readme", "tree", "releases"} & set(changed))
            if unchanged_core and prev_eval and not substantive_meta:
                # Reuse the previous evaluation and marks for unchanged material.
                evaluation = dict(prev_eval)
                evaluation["repo_key"] = key
                evaluation["evaluation_reused_from_history"] = True
                for field in ("stars", "forks", "pushed_at", "archived"):
                    if cur.get(field) is not None:
                        evaluation[field] = cur.get(field)
                entry["reused_unchanged"] = True
                entry["reused_components"] = ["readme", "tree", "releases"]
                entry["status"] = "unchanged" if not metadata_changes else "changed"
            else:
                evaluation = _evaluate_candidate(cur, groups, "projects", now_iso=now_iso,
                                                 constraints=[], direct=True)
                evaluation["repo_key"] = key
                evaluation["discovered_via"] = cur["discovered_via"]
                evaluation["evaluation_reused_from_history"] = False
                entry["status"] = "changed"
            evaluation["history"] = {k: entry[k] for k in ("status", "reused_unchanged", "reused_components",
                                                            "changed_fields", "important_changes",
                                                            "conclusion_changed")}
            evaluation["name"] = prev.get("name") or display
            evaluation["url"] = prev["url"]
            prev_status, prev_score = prev_eval.get("status"), prev_eval.get("score")
            if prev_status is not None and (evaluation.get("status") != prev_status
                                            or (prev_score is not None and abs(float(evaluation.get("score") or 0) - float(prev_score)) > _EPS)):
                entry["conclusion_changed"] = True
                evaluation["history"]["conclusion_changed"] = True
            if important or "archived" in metadata_changes:
                evaluation["needs_context_review"] = True
                gaps.append({"platform": "history", "kind": "context_review_required",
                             "error_class": "NEEDS_CONTEXT_REVIEW",
                             "detail": f"{display} 有重要变化（删除/行为/依赖等），已保留上下文，需结合上下文核对影响"})
            evaluations.append(evaluation)
            history_repos.append(entry)
            attempts.append(attempt); round1_queries.append(attempt)
            emit(f"[research] 历史对照 {display} -> {entry['status']}"
                 + ("（复用未变化部分）" if entry["reused_unchanged"] else f"（变化：{','.join(entry['changed_fields']) or '无'}）"))
        evaluations.sort(key=lambda e: (-float(e.get("score") or 0.0), e["repo_key"]))
        recommended = [e for e in evaluations if e.get("status") == "recommended"]
        history = {"schema": "air.research.history_diff.v1", "mode": "followup",
                   "baseline_ok": True, "history_dir": snapshot["history_dir"],
                   "previous_time": snapshot["previous_time"], "repos": history_repos,
                   "summary": {"unchanged": sum(1 for r in history_repos if r["status"] == "unchanged"),
                               "changed": sum(1 for r in history_repos if r["status"] == "changed"),
                               "missing": sum(1 for r in history_repos if r["status"] == "missing"),
                               "check_failed": sum(1 for r in history_repos if r["status"] == "check_failed"),
                               "important_changes": sum(len(r["important_changes"]) for r in history_repos)},
                   "reuse": {"reused_unchanged": sum(1 for r in history_repos if r["reused_unchanged"]),
                             "reused_components": sum(len(r["reused_components"]) for r in history_repos)}}
        history["diff_path"] = str(run_dir / "history_diff.json")
        # write history_diff.json next to other artifacts
        try:
            (run_dir / "history_diff.json").write_text(json.dumps(history, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        except OSError:
            pass

    if not snapshot["baseline_ok"]:
        recommended = []
    else:
        recommended = [e for e in evaluations if e.get("status") == "recommended"]
    needs_verification = needs
    insufficient_list = insufficient + [e for e in evaluations if e.get("status") not in ("recommended",)]

    platform_summary = {"github": {"requested": True, "attempted": len(attempts),
                                   "ok": sum(1 for a in attempts if a["status"] == "ok"),
                                   "empty": 0, "errors": sum(1 for a in attempts if a["status"] == "error"),
                                   "error_classes": {}, "results": len(evaluations),
                                   "status": "ok" if snapshot["baseline_ok"] and any(a["status"] == "ok" for a in attempts) else "error"}}
    complete = bool(snapshot["baseline_ok"] and recommended and not gaps)
    if not snapshot["baseline_ok"]:
        status = "证据不足"
    elif complete:
        status = "完整通过"
    else:
        status = "部分完成"
    coverage = {
        "schema": "air.research.coverage.v1", "research_type": "projects", "history": history,
        "direct_repo": None, "query_terms": {"english": parsed_terms["en_terms"],
                                              "chinese_pieces": parsed_terms["zh_pieces"],
                                              "chinese_verbs": parsed_terms["zh_verbs"]},
        "hard_constraints": [], "relaxed_queries_executed": [], "target_platforms": ["github"],
        "required_platforms": ["github"], "platforms": platform_summary,
        "rounds": [{"round": 1, "queries": round1_queries,
                    "sources_attempted": ["github"] if attempts else [],
                    "new_independent_projects": [], "new_independent_count": 0,
                    "counterexamples_and_rejections": [{"repo": e.get("repo"), "reason": e.get("reason")}
                                                       for e in insufficient_list],
                    "open_questions": [r["repo"] for r in history_repos if r["status"] == "check_failed"],
                    "next_steps": ([f"核对变化：{r['repo']}" for r in history_repos if r["important_changes"]]
                                   + [f"补查不可访问：{r['repo']}" for r in history_repos if r["status"] == "check_failed"])},
                   {"round": 2, "queries": [], "sources_attempted": [], "new_independent_projects": [],
                    "new_independent_count": 0, "counterexamples_and_rejections": [], "open_questions": [],
                    "next_steps": []}],
        "gaps": gaps,
        "needs_verification": [{"name": n.get("repo"), "reason": n.get("reason")} for n in needs],
        "completion": {"status": status, "complete": complete,
                       "required_sources_ok": bool(snapshot["baseline_ok"]),
                       "all_sources_ok": bool(snapshot["baseline_ok"]),
                       "has_recommendation": bool(recommended),
                       "untracked_high_value_leads": [],
                       "criteria": ["历史基线与同一项目已确认且材料完整", "当前状态已核实",
                                    "未变化部分复用、变化项重新评估并保留上下文", "缺失/失败项如实列出"]},
    }
    recall = {"candidate_pool": len(evaluations), "recommended_count": len(recommended),
              "needs_verification_count": len(needs_verification),
              "insufficient_count": len(insufficient_list),
              "discovery_paths": {"history": len(evaluations)} if evaluations else {},
              "recommended_low_star": [], "recommended_by_social": [],
              "rejected_high_star_mismatch": [], "concept_only": [], "social_posts_parsed": 0,
              "social_reposts_deduplicated": 0, "cycles_stopped": 0, "pruned_branches": 0,
              "alias_leads": [], "hard_constraints": [], "missing_constraint_rejections": [],
              "relaxed_queries_executed": [], "missed_reasons": [g.get("detail") for g in gaps]}
    evidence_pack = {"schema": "air.research.evidence.v2", "run_id": plan.get("run_id"),
                     "query": plan.get("query_raw"), "research_type": "projects",
                     "window": plan.get("window"), "plan": plan, "items": items,
                     "uncertain": [], "undated": [], "excluded": [], "coverage": coverage}
    budget_payload = {"used_total": budget.used, "remaining_total": max(0, budget.total - budget.used),
                      "ledger": budget.ledger, "by_kind": budget.by_kind(), "by_platform": budget.by_platform(),
                      "elapsed_s": round(time.monotonic() - budget.started, 3),
                      "limits": {"max_requests": budget.total, "depth": depth}}
    return {"evidence_pack": evidence_pack, "evaluations": evaluations,
            "recommended": recommended, "needs_verification": needs_verification,
            "insufficient": insufficient_list, "recall": recall, "coverage": coverage,
            "budget": budget_payload, "rounds": [coverage["rounds"][0], coverage["rounds"][1]],
            "budget_exhausted": budget.exhausted(), "history": history}


def write_discovery_outputs(plan, run_dir, result):
    """Write evidence/coverage/rounds/budget/synthesis_request/plan/state/manifest."""
    run_dir = Path(run_dir)

    def write_json(path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    write_json(run_dir / "plan.json", plan)
    write_json(run_dir / "evidence.json", result["evidence_pack"])
    write_json(run_dir / "coverage.json", result["coverage"])
    write_json(run_dir / "rounds" / "round_1.json", result["rounds"][0])
    write_json(run_dir / "rounds" / "round_2.json", result["rounds"][1])
    write_json(run_dir / "budget.json", result["budget"])
    write_json(run_dir / "evaluation.json", {"schema": "air.research.discovery_evaluation.v1",
                                              "evaluations": result["evaluations"],
                                              "recall": result["recall"],
                                              "history": result.get("history")})
    if result.get("history") and result["history"].get("diff_path"):
        write_json(Path(result["history"]["diff_path"]), result["history"])
    write_json(run_dir / "state.json", {"run_id": plan.get("run_id"), "plan": plan,
                                        "budget": result["budget"], "status": "needs_host_synthesis"})
    from .digest import digest_evidence, digest_pointer
    digest = digest_evidence(result["evidence_pack"], run_dir)
    evidence_items = []
    for item in result["evidence_pack"]["items"]:
        ptr = digest_pointer((digest.get("items") or {}).get(item["evidence_id"]))
        entry = {"evidence_id": item["evidence_id"], "kind": item.get("kind"),
                 "platform": item.get("platform"), "url": item.get("url"),
                 "title": item.get("title"), "created_at": item.get("created_at"),
                 "digest": ptr, "meta": item.get("meta") or {},
                 "discovered_via": item.get("discovered_via") or []}
        if ptr.get("mode") == "chunk_files":
            entry["body"] = ""
        else:
            entry["body"] = item.get("body") or ""
        evidence_items.append(entry)
    request = {
        "schema": "air.research.discovery_request.v1",
        "research_type": result["coverage"]["research_type"],
        "run_id": plan.get("run_id"), "query": plan.get("query_raw"),
        "intent": plan.get("intent"),
        "requirements": result["coverage"].get("requirements") or [],
        "instructions": discovery_instructions(result["coverage"]["research_type"]),
        "candidates": [{"repo": e["repo"], "url": e["url"], "status": e["status"], "reason": e["reason"],
                        "score": e.get("score"), "stars": e.get("stars"),
                        "evidence_quotes": e.get("evidence_quotes") or [],
                        "implementation_paths": e.get("implementation_paths") or [],
                        "social_evidence_ids": e.get("social_evidence_ids") or [],
                        "discovered_via": e.get("discovered_via") or [],
                        "constraint_checks": e.get("constraint_checks") or [],
                        "missing_constraints": e.get("missing_constraints") or [],
                        "unverified_constraints": e.get("unverified_constraints") or []}
                       for e in result["evaluations"]],
        "coverage_summary": {"status": result["coverage"]["completion"]["status"],
                             "gaps": result["coverage"]["gaps"],
                             "needs_verification": result["coverage"]["needs_verification"]},
        "evidence": evidence_items,
    }
    write_json(run_dir / "synthesis_request.json", request)
    manifest = {
        "run_id": plan.get("run_id"), "status": "needs_host_synthesis",
        "research_type": result["coverage"]["research_type"],
        "query": plan.get("query_raw"), "window": plan.get("window"),
        "counts": {"evidence_items": len(result["evidence_pack"]["items"]),
                   "candidates": len(result["evaluations"]),
                   "recommended": len(result["recommended"]),
                   "needs_verification": len(result["needs_verification"]),
                   "insufficient": len(result["insufficient"])},
        "acceptance": result["coverage"]["completion"],
        "synthesis_request_path": str(run_dir / "synthesis_request.json"),
        "evidence_path": str(run_dir / "evidence.json"),
        "coverage_path": str(run_dir / "coverage.json"),
        "next_step": (f"宿主阅读 synthesis_request.json 后写 {run_dir / 'synthesis.json'}"
                      f"（schema=air.research.discovery_synthesis.v1），再运行 air research --resume {run_dir} --synthesis {run_dir / 'synthesis.json'} --json"),
    }
    write_json(run_dir / "manifest.json", manifest)
    return request


def discovery_instructions(research_type):
    if research_type == "projects":
        return {
            "role": "宿主模型只根据本轮已读来源写项目比较与推荐，不联网补料、不运行陌生仓库、不编造实现。",
            "output": "写入 synthesis.json（schema=air.research.discovery_synthesis.v1）：{projects:[{name, repo, url, mechanism, why, evidence:[{evidence_id, quote}], conditions:[{requirement, evidence_id, quote, decision, rationale}], limitations, alternatives, status}], comparison_notes, gaps}。conditions 必须覆盖 requirements 中每一条 label，并逐条写宿主语义判定 decision。",
            "quote_rule": "quote 必须是对应 evidence_id 的 body 或 context 中逐字连续的短引；implementation evidence 至少一条来自 readme:/tree:/release: 条目，不能只引 repo_metadata 或社媒帖子。每条引用的采集端 meta.repo 必须与该项目的 repo 一致，不能把他仓原文放到本仓名下。",
            "condition_rule": "逐条条件核验：对 requirements 中每个 label，在 conditions 写一条 requirement（与 label 完全一致）、evidence_id、逐字 quote、宿主判定 decision（supports / contradicts / needs_verification）与简短 rationale。宿主负责判断该引文里的动作、对象与限制是否确实属于同一操作：组合条件（kind=composite）必须由同一句连续原文同时支持动作、对象与全部限制，像“批量缩放照片，但去背景仅支持单张”这类同句不同操作要判 contradicts 或 needs_verification；没有直接证据就不要判 supports，项目写 needs_verification 或省略。程序只校验逐字引文、仓库归属、来源类型、当前能力章节与判定绑定，不再用词语同现自动确认语义；缺少 decision 或宿主未判 supports 的一律不推荐。",
            "scoring_rule": "按机制、实现证据、完整性、维护情况、可借鉴之处与局限比较；星标只作辅助，不作为门槛，不因作者名气或同名推荐。",
        }
    return {
        "role": "宿主模型只根据本轮已读来源整理可照做的方法、示例、适用条件与反例。",
        "output": "写入 synthesis.json（schema=air.research.discovery_synthesis.v1）：{methods:[{name, repo, url, summary, steps:[], example_before, example_after, authored_example:true/false, evidence:[{evidence_id, quote}], applicability, counterexample}], comparison_notes, gaps}。",
        "quote_rule": "source evidence 的 quote 必须逐字出自对应 evidence_id；自拟的前后改写示例必须标 authored_example=true，不得伪装成来源引用，也不得声称未经对比实验的提升幅度。",
    }


# ------------------------------------------------------------------ project validation

def _quote_in_text(text, quote):
    needle = normalize_quote_text(quote)
    if not needle:
        return False
    return needle in normalize_quote_text(text or "")


def _quote_in_item(item, quote):
    return _quote_in_text(item.get("body") or "", quote)


_REPO_SCOPED_EVIDENCE_KINDS = {"repo_metadata", "repo_readme", "repo_tree", "repo_release"}

_HOST_SUPPORT_DECISIONS = {"supports", "support", "supported", "direct_support", "confirm", "confirmed"}
_HOST_CONTRADICT_DECISIONS = {"contradicts", "contradict", "contradicted", "counterexample",
                              "conflicts", "mismatch", "refutes"}
_HOST_UNVERIFIED_DECISIONS = {"needs_verification", "insufficient_evidence", "background_only",
                              "unclear", "unknown", "not_verified"}


def _normalize_host_decision(value):
    text = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    if not text:
        return None
    if text in _HOST_SUPPORT_DECISIONS:
        return "supports"
    if text in _HOST_CONTRADICT_DECISIONS:
        return "contradicts"
    if text in _HOST_UNVERIFIED_DECISIONS:
        return "needs_verification"
    return "invalid"


def _evidence_source_repo(item):
    """Return the canonical repo recorded by the collector in ``meta.repo``."""
    if not isinstance(item, dict):
        return None
    meta = item.get("meta")
    if not isinstance(meta, dict):
        return None
    return _canonical_repo(meta.get("repo"))


def validate_discovery_synthesis(synthesis, evidence_pack, evaluation=None):
    """Typed validation for project/method recommendations (no vote ranking)."""
    items = {it["evidence_id"]: it for it in evidence_pack.get("items") or []}
    coverage = evidence_pack.get("coverage") or {}
    research_type = evidence_pack.get("research_type") or coverage.get("research_type") or "projects"
    eval_by_key = {e["repo_key"]: e for e in (evaluation or {}).get("evaluations") or []}
    requirement_issues = []
    ownership_issues = []
    cross_repo_clues = []
    if research_type == "projects":
        coverage_requirements = coverage.get("requirements")
        if isinstance(coverage_requirements, list) and coverage_requirements:
            requirements = coverage_requirements
        elif coverage.get("hard_constraints"):
            host_used = ((coverage.get("query_expansion") or {}).get("search_terms_used")
                         or (coverage.get("query_expansion") or {}).get("host_terms_used") or [])
            requirements = build_requirement_profiles(coverage.get("hard_constraints") or [], host_used)
        else:
            requirements = []
    else:
        requirements = []
    requirement_labels = [str(profile.get("label") or "") for profile in requirements
                          if profile.get("label")]
    raw_entries = (synthesis.get("projects") if research_type == "projects" else synthesis.get("methods"))
    if raw_entries is None:
        raw_entries = synthesis.get("projects") or synthesis.get("methods") or []
    if not isinstance(raw_entries, list):
        raw_entries = []
    recommendations, needs_verification, insufficient, rejected, citation_issues, duplicates = [], [], [], [], [], []
    seen_repos = set()
    for index, raw in enumerate(raw_entries):
        if not isinstance(raw, dict):
            rejected.append({"index": index, "reason": "entry_not_object"})
            continue
        repo_value = raw.get("repo") or raw.get("url") or ""
        key = _canonical_repo(repo_value)
        name = str(raw.get("name") or raw.get("repo") or "").strip()
        if not name:
            rejected.append({"index": index, "reason": "missing_name"})
            continue
        if not key:
            needs_verification.append({"name": name, "repo": raw.get("repo"), "reason": "no_repo_reference",
                                       "status": "needs_verification"})
            continue
        if key in seen_repos:
            duplicates.append(key)
            continue
        seen_repos.add(key)
        evaluation_entry = eval_by_key.get(key) or {}
        # Verify quotes verbatim.
        verified_evidence = []
        for evidence in raw.get("evidence") or []:
            if not isinstance(evidence, dict):
                continue
            eid = str(evidence.get("evidence_id") or "")
            quote = str(evidence.get("quote") or "")
            item = items.get(eid)
            if item is None:
                citation_issues.append({"repo": key, "evidence_id": eid, "reason": "unknown_evidence_id"})
                continue
            if not _quote_in_item(item, quote):
                citation_issues.append({"repo": key, "evidence_id": eid, "reason": "quote_not_found_in_source"})
                continue
            source_repo = _evidence_source_repo(item)
            if source_repo is None:
                ownership_issues.append({"repo": key, "evidence_id": eid,
                                         "reason": "missing_source_repo"})
                continue
            if source_repo != key:
                ownership_issues.append({"repo": key, "evidence_id": eid,
                                         "source_repo": source_repo,
                                         "reason": "evidence_repo_mismatch"})
                cross_repo_clues.append({"target_repo": key, "source_repo": source_repo,
                                         "evidence_id": eid, "quote": quote,
                                         "kind": item.get("kind"), "where": "evidence"})
                continue
            verified_evidence.append({"evidence_id": eid, "quote": quote, "kind": item.get("kind"),
                                      "url": item.get("url"), "title": item.get("title"),
                                      "source_repo": source_repo})
        if not verified_evidence:
            insufficient.append({"name": name, "repo": key, "reason": "no_verified_source_quote",
                                 "status": "insufficient"})
            continue
        # Implementation / content gate: at least one quote from a substantive source.
        allowed_kinds = (("repo_readme", "repo_tree", "repo_release") if research_type == "projects"
                         else ("repo_readme", "social_post", "repo_release", "repo_tree"))
        impl_evidence = [e for e in verified_evidence if e.get("kind") in allowed_kinds]
        eval_status = evaluation_entry.get("status")
        eval_reason = evaluation_entry.get("reason")
        entry_status = str(raw.get("status") or "recommended")
        if eval_status in ("concept_only", "insufficient_content", "off_topic"):
            insufficient.append({"name": name, "repo": key, "reason": f"evaluation_{eval_status}:{eval_reason}",
                                 "status": "insufficient"})
            continue
        if not impl_evidence:
            insufficient.append({"name": name, "repo": key, "reason": "no_substantive_implementation_quote",
                                 "status": "insufficient"})
            continue
        promotable_composite = str(eval_reason or "").startswith("composite_requirement_requires_evidence")
        if research_type == "projects" and eval_status not in ("recommended", "reference_only", None):
            if eval_status == "needs_verification" and not promotable_composite:
                needs_verification.append({"name": name, "repo": key,
                                           "reason": eval_reason or "evaluation_needs_verification",
                                           "status": "needs_verification",
                                           "evidence": verified_evidence})
                continue
        if entry_status == "needs_verification":
            needs_verification.append({"name": name, "repo": key, "reason": raw.get("reason") or "host_marked_needs_verification",
                                       "status": "needs_verification", "evidence": verified_evidence})
            continue
        requirement_evidence = []
        if research_type == "projects" and requirements:
            conditions = raw.get("conditions")
            if conditions is None:
                conditions = raw.get("requirement_evidence")
            condition_rows = conditions if isinstance(conditions, list) else []
            by_requirement = {}
            contradictory_requirements = set()
            for cond in condition_rows:
                if not isinstance(cond, dict):
                    requirement_issues.append({"repo": key, "requirement": None,
                                               "reason": "condition_not_object"})
                    continue
                req = str(cond.get("requirement") or "").strip()
                if req not in requirement_labels:
                    requirement_issues.append({"repo": key, "requirement": req or None,
                                               "reason": "unknown_requirement"})
                    continue
                eid = str(cond.get("evidence_id") or "")
                quote = str(cond.get("quote") or "")
                item = items.get(eid)
                if item is None:
                    requirement_issues.append({"repo": key, "requirement": req,
                                               "evidence_id": eid, "reason": "unknown_evidence_id"})
                    continue
                if not _quote_in_item(item, quote):
                    requirement_issues.append({"repo": key, "requirement": req,
                                               "evidence_id": eid,
                                               "reason": "quote_not_found_in_source"})
                    continue
                current_text = _strip_future_sections(item.get("body") or "")
                if not _quote_in_text(current_text, quote):
                    requirement_issues.append({"repo": key, "requirement": req,
                                               "evidence_id": eid,
                                               "reason": "condition_quote_outside_current_capability"})
                    continue
                if item.get("kind") not in allowed_kinds:
                    requirement_issues.append({"repo": key, "requirement": req,
                                               "evidence_id": eid,
                                               "reason": "condition_not_substantive_source"})
                    continue
                source_repo = _evidence_source_repo(item)
                if source_repo is None:
                    ownership_issues.append({"repo": key, "requirement": req,
                                             "evidence_id": eid,
                                             "reason": "condition_source_repo_missing"})
                    requirement_issues.append({"repo": key, "requirement": req,
                                               "evidence_id": eid,
                                               "reason": "condition_source_repo_missing"})
                    continue
                if source_repo != key:
                    ownership_issues.append({"repo": key, "requirement": req,
                                             "evidence_id": eid,
                                             "source_repo": source_repo,
                                             "reason": "condition_source_repo_mismatch"})
                    cross_repo_clues.append({"target_repo": key, "source_repo": source_repo,
                                             "requirement": req, "evidence_id": eid,
                                             "quote": quote, "kind": item.get("kind"),
                                             "where": "conditions"})
                    requirement_issues.append({"repo": key, "requirement": req,
                                               "evidence_id": eid,
                                               "reason": "condition_source_repo_mismatch"})
                    continue
                decision = _normalize_host_decision(
                    cond.get("decision") or cond.get("semantic_decision") or cond.get("verdict"))
                if decision is None:
                    requirement_issues.append({"repo": key, "requirement": req,
                                               "evidence_id": eid,
                                               "reason": "missing_host_decision"})
                    continue
                if decision == "invalid":
                    requirement_issues.append({"repo": key, "requirement": req,
                                               "evidence_id": eid,
                                               "reason": "invalid_host_decision"})
                    continue
                if decision == "contradicts":
                    contradictory_requirements.add(req)
                    requirement_issues.append({"repo": key, "requirement": req,
                                               "evidence_id": eid,
                                               "reason": "host_decision_contradicts"})
                    continue
                if decision == "needs_verification":
                    requirement_issues.append({"repo": key, "requirement": req,
                                               "evidence_id": eid,
                                               "reason": "host_decision_needs_verification"})
                    continue
                record = {"requirement": req, "evidence_id": eid, "quote": quote,
                          "kind": item.get("kind"), "url": item.get("url"),
                          "title": item.get("title"), "source_repo": source_repo,
                          "decision": "supports",
                          "rationale": str(cond.get("rationale") or cond.get("why") or "").strip()[:400],
                          "matched": "host_supports"}
                by_requirement.setdefault(req, []).append(record)
                if not any(ev["evidence_id"] == eid and ev["quote"] == quote
                           for ev in verified_evidence):
                    verified_evidence.append({"evidence_id": eid, "quote": quote,
                                              "kind": item.get("kind"),
                                              "url": item.get("url"), "title": item.get("title"),
                                              "source_repo": source_repo})
            for profile in requirements:
                req = str(profile.get("label"))
                if by_requirement.get(req) and req not in contradictory_requirements:
                    continue
            missing_requirements = [
                str(profile.get("label")) for profile in requirements
                if (not by_requirement.get(str(profile.get("label")))
                    or str(profile.get("label")) in contradictory_requirements)
            ]
            if missing_requirements:
                for req in missing_requirements:
                    requirement_issues.append({"repo": key, "requirement": req,
                                               "reason": "missing_requirement_evidence"})
                reason_prefix = ("host_requirement_contradicted:"
                                 if contradictory_requirements
                                 else "insufficient_requirement_evidence:")
                reason_labels = (sorted(contradictory_requirements)
                                 if contradictory_requirements else missing_requirements)
                needs_verification.append({
                    "name": name, "repo": key,
                    "reason": reason_prefix + ",".join(reason_labels),
                    "status": "needs_verification", "evidence": verified_evidence,
                    "requirements": [{"requirement": str(profile.get("label")),
                                      "kind": profile.get("kind"),
                                      "matched": bool(by_requirement.get(str(profile.get("label"))))
                                      and str(profile.get("label")) not in contradictory_requirements,
                                      "decision": ("contradicts"
                                                   if str(profile.get("label")) in contradictory_requirements
                                                   else ("supports" if by_requirement.get(str(profile.get("label"))) else None))}
                                     for profile in requirements],
                })
                continue
            requirement_evidence = [
                by_requirement[str(profile.get("label"))][0] for profile in requirements
            ]
            impl_evidence = [e for e in verified_evidence if e.get("kind") in allowed_kinds]
        independent_sources = sorted({e["kind"] for e in verified_evidence})
        evaluation_view = {k: evaluation_entry.get(k) for k in
                           ("status", "reason", "score", "relevance", "implementation_strength",
                            "maintenance", "completeness", "stars", "stars_aux", "pushed_at", "archived",
                            "discovered_via", "implementation_paths", "code_file_count", "readme_chars",
                            "mechanism_signature", "constraint_checks", "missing_constraints",
                            "unverified_constraints")}
        if research_type == "projects" and requirements:
            evaluation_view["constraint_checks"] = [
                {"constraint": record["requirement"],
                 "kind": next((profile.get("kind") for profile in requirements
                               if str(profile.get("label")) == record["requirement"]), "simple"),
                 "matched": True, "matched_variant": record.get("matched"),
                 "decision": record.get("decision"), "rationale": record.get("rationale"),
                 "evidence_id": record.get("evidence_id")}
                for record in requirement_evidence
            ]
            evaluation_view["missing_constraints"] = []
            evaluation_view["unverified_constraints"] = []
            if eval_status != "recommended":
                evaluation_view["pre_synthesis_status"] = eval_status
                evaluation_view["pre_synthesis_reason"] = eval_reason
                evaluation_view["status"] = "recommended"
                evaluation_view["reason"] = "requirement_evidence_verified"
        entry = {
            "name": name, "repo": key, "url": raw.get("url") or f"https://github.com/{key}",
            "mechanism": raw.get("mechanism") or raw.get("summary") or "",
            "why": raw.get("why") or "",
            "limitations": raw.get("limitations") or "", "alternatives": raw.get("alternatives") or "",
            "steps": raw.get("steps") or [], "example_before": raw.get("example_before") or "",
            "example_after": raw.get("example_after") or "",
            "authored_example": bool(raw.get("authored_example")),
            "applicability": raw.get("applicability") or raw.get("limitations") or "",
            "counterexample": raw.get("counterexample") or "",
            "evidence": verified_evidence, "independent_source_kinds": independent_sources,
            "implementation_evidence_count": len(impl_evidence),
            "requirement_evidence": requirement_evidence,
            "requirements_checked": [record["requirement"] for record in requirement_evidence],
            "score": evaluation_entry.get("score", 0.0),
            "evaluation": evaluation_view,
        }
        if entry["authored_example"]:
            entry["authored_example_note"] = "自拟示例：非来源引用，未做对比实验，不声称提升幅度"
        recommendations.append(entry)
    verified_repos = {r["repo"] for r in recommendations}
    verified_repos.update(
        _canonical_repo(n.get("repo") or n.get("name") or "")
        for n in insufficient
        if _canonical_repo(n.get("repo") or n.get("name") or "")
    )
    pending_repos = {
        _canonical_repo(n.get("repo") or n.get("name") or "") or str(n.get("repo") or n.get("name") or "").lower()
        for n in needs_verification
    }
    for item in coverage.get("needs_verification") or []:
        if not isinstance(item, dict):
            continue
        ident = str(item.get("repo") or item.get("name") or "").strip()
        key = _canonical_repo(ident) or ident.lower()
        if not key or key in verified_repos or key in pending_repos:
            continue
        needs_verification.append({
            "name": item.get("name") or ident,
            "repo": item.get("repo") or ident,
            "reason": item.get("reason") or "needs_verification",
            "status": "needs_verification",
            "post": item.get("post"),
        })
        pending_repos.add(key)
    # Repos excluded before host synthesis (off-topic branches, concept-only
    # lists, insufficient content) stay visible in the validated brief instead
    # of being reported as zero "insufficient".
    known_insufficient = set()
    for row in insufficient:
        ident = str(row.get("repo") or row.get("name") or "").strip()
        key = _canonical_repo(ident) or ident.lower()
        if key:
            known_insufficient.add(key)
    for ev in (evaluation or {}).get("evaluations") or []:
        ev_status = str(ev.get("status") or "")
        if ev_status not in ("concept_only", "insufficient_content", "off_topic", "reference_only"):
            continue
        ident = str(ev.get("repo") or ev.get("repo_key") or ev.get("name") or "").strip()
        key = _canonical_repo(ident) or ident.lower()
        if not key or key in known_insufficient:
            continue
        ev_reason = str(ev.get("reason") or "").strip()
        insufficient.append({
            "name": ev.get("name") or ident,
            "repo": ident,
            "reason": f"evaluation_{ev_status}" + (f":{ev_reason}" if ev_reason else ""),
            "status": "insufficient",
        })
        known_insufficient.add(key)
    recommendations.sort(key=lambda e: (-len(e["independent_source_kinds"]), -len(e["evidence"]),
                                        -float(e.get("score") or 0.0), e["repo"]))
    for rank, entry in enumerate(recommendations, 1):
        entry["rank"] = rank
    gaps = list(coverage.get("gaps") or [])
    history = (evaluation or {}).get("history") or coverage.get("history")
    status_counts = {"recommended": len(recommendations), "needs_verification": len(needs_verification),
                     "insufficient": len(insufficient), "rejected": len(rejected)}
    completion = dict(coverage.get("completion") or {})
    if citation_issues:
        completion["status"] = "部分完成" if recommendations else "证据不足"
        completion["complete"] = False
        gaps.append({"platform": "validation", "kind": "unverified",
                     "detail": f"{len(citation_issues)} 条引文未能在来源中逐字定位，已丢弃"})
    elif ownership_issues:
        completion["status"] = "部分完成" if recommendations else "证据不足"
        completion["complete"] = False
        gaps.append({"platform": "validation", "kind": "evidence_ownership_mismatch",
                     "detail": f"{len(ownership_issues)} 条证据的来源仓库与目标仓库不一致或缺少采集归属，"
                               "已降为线索，不能为推荐背书"})
    elif requirement_issues:
        completion["status"] = "部分完成" if recommendations else "证据不足"
        completion["complete"] = False
        gaps.append({"platform": "validation", "kind": "insufficient_requirement_evidence",
                     "detail": f"{len(requirement_issues)} 项必要条件缺少同句逐字原文依据，相关候选已降为待核实"})
    elif recommendations and completion.get("complete") is False and not gaps:
        if (completion.get("requirement_evidence_pending")
                and completion.get("required_sources_ok") is not False
                and not completion.get("untracked_high_value_leads")):
            completion["complete"] = True
            completion["status"] = "完整通过"
        else:
            completion["status"] = "部分完成"
    elif recommendations and completion.get("complete"):
        completion["status"] = "完整通过"
    elif not recommendations:
        completion["status"] = "证据不足"
    completion["has_recommendation"] = bool(recommendations)
    return {
        "schema": "air.research.discovery_validation.v1",
        "research_type": research_type,
        "recommendations": recommendations,
        "needs_verification": needs_verification,
        "insufficient": insufficient,
        "rejected": rejected,
        "duplicates_removed": duplicates,
        "citation_issues": citation_issues,
        "ownership_issues": ownership_issues,
        "cross_repo_clues": cross_repo_clues,
        "requirement_issues": requirement_issues,
        "requirements": requirements,
        "status_counts": status_counts,
        "recall": (evaluation or {}).get("recall") or {},
        "coverage": coverage,
        "gaps": gaps,
        "completion": completion,
        "history": history,
        "verification": {
            "program_checks": [
                "每条推荐的 repo 能对应本轮证据条目",
                "每条引文逐字（空白归一后）出现在对应 evidence_id 的来源正文中",
                "每条 evidence 与 conditions 引文都核对采集端 meta.repo 与目标仓库标准化标识，缺失或错仓只作线索、不为本仓能力背书",
                "至少一条引文来自 readme/tree/release（方法题可含社媒帖）",
                "每个必要条件都有宿主显式判定 decision=supports 的逐字引文绑定；程序不复用词语同现自动确认复合语义",
                "宿主判 contradicts / needs_verification、缺少 decision 或缺少必要条件证据的候选降为待核实，不能进入正式推荐或完整通过",
                "评估为 concept_only / off_topic 的仓库不能作为推荐",
                "自拟示例标记 authored_example，不计入来源证据",
                "按独立来源类型数、证据条数、评估分排序，不使用讨论热度或星标排名",
            ],
            "semantic_boundary": "动作、对象与限制是否属于同一操作的语义判断由宿主模型完成并写入 conditions.decision/rationale；程序只校验证据真实性、仓库归属、当前能力章节、逐项完整性与判定绑定，不再把词语同现当作语义确认，不运行陌生仓库。",
        },
    }


# ------------------------------------------------------------------ report/answer

def _esc(value):
    text = " ".join(str(value or "").split())
    for ch in "\\[]()*_`#<>|":
        text = text.replace(ch, "\\" + ch)
    return text


def _safe_url(url):
    url = str(url or "").strip()
    if re.match(r"^https?://[^\s()<>]+$", url):
        return url
    return ""


def _reason_text(reason):
    """Turn machine requirement reasons into a readable short label."""
    text = str(reason or "")
    prefixes = (
        ("composite_requirement_requires_evidence:", "组合条件缺少同句原文依据："),
        ("insufficient_requirement_evidence:", "必要条件缺少逐字依据，已降为待核实："),
        ("host_requirement_contradicted:", "宿主判定必要条件与证据矛盾，已降为待核实："),
    )
    for prefix, label in prefixes:
        if text.startswith(prefix):
            return label + text[len(prefix):]
    return text


_CONDITION_REASON_TEXT = {
    "condition_not_object": "条件条目格式无效",
    "unknown_requirement": "条件名称不在必要需求列表中",
    "unknown_evidence_id": "证据编号不存在",
    "quote_not_found_in_source": "引文未能逐字定位到来源",
    "condition_quote_outside_current_capability": "引文来自未来/计划章节，不能证明当前能力",
    "condition_not_substantive_source": "条件引文不是 README/目录/发布说明等实现依据",
    "condition_source_repo_missing": "条件引文缺少采集端来源仓库归属，不能为本仓能力背书",
    "condition_source_repo_mismatch": "条件引文来源仓库与目标仓库不一致，只能作为线索",
    "missing_host_decision": "缺少宿主对该条件的语义判定（supports/contradicts/needs_verification）",
    "invalid_host_decision": "宿主语义判定取值无效",
    "host_decision_contradicts": "宿主判定该引文与条件矛盾",
    "host_decision_needs_verification": "宿主判定该条件仍需核实",
    "missing_requirement_evidence": "缺少此项条件的逐字原文依据",
}


def render_discovery_report(*, plan, evidence_pack, validation, evaluation, report_path=None):
    research_type = validation.get("research_type") or "projects"
    coverage = validation.get("coverage") or {}
    recs = validation.get("recommendations") or []
    needs = validation.get("needs_verification") or []
    insuff = validation.get("insufficient") or []
    gaps = validation.get("gaps") or []
    completion = validation.get("completion") or {}
    status = completion.get("status") or "部分完成"
    window = evidence_pack.get("window") or {}
    platforms = coverage.get("platforms") or {}
    title = "开源项目" if research_type == "projects" else "方法与指南"
    lines = [f"# AIR research 简报：{_esc(plan.get('query_raw'))}", ""]
    lines.append(f"> **验收状态：{status}**")
    window_label = ("截至 " + str(window.get("end_utc")) + "（不设起始，用户未限定时间）"
                    if window.get("open_ended") else
                    f"{window.get('start_utc')} 至 {window.get('end_utc')}（{window.get('days')} 天）")
    lines.append(f"> 运行 `{_esc(plan.get('run_id'))}` ｜ 类型：{research_type} ｜ 时间范围（UTC）：{_esc(window_label)} ｜ 深度 {_esc(plan.get('depth'))}")
    lines.append(f"> 目标来源：{', '.join(coverage.get('target_platforms') or [])} ｜ 只代表本轮实际读到的来源与样本，不代表全网完整盘点。")
    lines.append("")
    lines.append("## 一屏摘要")
    lines.append("")
    source_bits = []
    for platform in coverage.get("target_platforms") or []:
        info = platforms.get(platform) or {}
        bit = f"{platform} {info.get('status', 'not_run')}"
        if info.get("errors"):
            bit += f"（错误 {info.get('errors')}）"
        source_bits.append(bit)
    lines.append(f"- **来源尝试**：{'；'.join(source_bits) or '无'}。")
    lines.append(f"- **推荐 {len(recs)} 条**" + (f"：{len(needs)} 条待核实，{len(insuff)} 条证据不足/未推荐。" if (needs or insuff) else "。"))
    for rec in recs[:6]:
        lines.append(f"  - {rec.get('rank')}. {_esc(rec.get('name'))}（`{_esc(rec.get('repo'))}`）：{_esc(rec.get('mechanism') or rec.get('why'))[:180]}")
    if not recs:
        lines.append("  - 没有条目同时通过主题相关性与实现/内容证据门槛，不硬凑推荐。")
    if needs:
        suffix = f" 等 {len(needs)} 条" if len(needs) > 4 else ""
        lines.append(f"- **待核实 {len(needs)} 条**：{'；'.join(_esc((n.get('repo') or n.get('name') or '') + '：' + _reason_text(n.get('reason'))) for n in needs[:4])}{suffix}。")
    if gaps:
        lines.append("- **缺口**：" + "；".join(_esc(f"{g.get('platform')}（{g.get('kind')}）") for g in gaps[:6]) + "。")
    history = validation.get("history") or {}
    if history.get("mode") == "followup":
        if history.get("baseline_ok"):
            summary = history.get("summary") or {}
            reuse = history.get("reuse") or {}
            lines.append(f"- **历史对照**：基线 {_esc(history.get('previous_time'))}；未变化 {summary.get('unchanged', 0)} 个、"
                         f"有变化 {summary.get('changed', 0)} 个、已缺失 {summary.get('missing', 0)} 个、核对失败 {summary.get('check_failed', 0)} 个；"
                         f"复用 {reuse.get('reused_unchanged', 0)} 个未变化项目（{reuse.get('reused_components', 0)} 项材料），"
                         f"重要变化 {summary.get('important_changes', 0)} 处。")
        else:
            lines.append("- **历史对照**：比较基线不足，不能把旧结论当作已核实的更新结果：" + "；".join(_esc(r) for r in history.get("reasons") or []) + "。")
    lines.append("")

    lines.append("## 一、来源尝试与状态")
    lines.append("")
    lines.append("| 来源 | 状态 | 尝试 | ok/空/错误 | 结果数 | 错误类 |")
    lines.append("| --- | --- | ---: | --- | ---: | --- |")
    for platform in coverage.get("target_platforms") or []:
        info = platforms.get(platform) or {}
        lines.append(f"| {platform} | {info.get('status')} | {info.get('attempted', 0)} | "
                     f"{info.get('ok', 0)}/{info.get('empty', 0)}/{info.get('errors', 0)} | "
                     f"{info.get('results', 0)} | {_esc(', '.join((info.get('error_classes') or {}).keys()) or '—')} |")
    lines.append("")
    lines.append("说明：平台失败与“确实没有结果”分开记；单次 403/限流只记为本次受限，不推断为 IP 原因。")
    lines.append("")

    lines.append(f"## 二、推荐清单（按机制与证据比较）")
    lines.append("")
    lines.append("排序依据：独立来源类型数、逐字可定位的证据条数、评估分（主题相关性、实现/内容证据、完整性、维护情况；星标只占极小辅助权重）。")
    lines.append("")
    if not recs:
        lines.append("本轮没有通过类型化校验的推荐。")
        lines.append("")
    for rec in recs:
        url = _safe_url(rec.get("url"))
        lines.append(f"### {rec.get('rank')}. {_esc(rec.get('name'))} ｜ `{_esc(rec.get('repo'))}`")
        lines.append("")
        if url:
            lines.append(f"- 仓库：{url}")
        if rec.get("mechanism"):
            lines.append(f"- 机制/做法：{_esc(rec.get('mechanism'))}")
        if rec.get("why"):
            lines.append(f"- 推荐理由：{_esc(rec.get('why'))}")
        if research_type == "methods":
            if rec.get("steps"):
                lines.append("- 步骤：" + "；".join(_esc(s) for s in rec.get("steps")))
            if rec.get("example_before") or rec.get("example_after"):
                tag = "（自拟示例，非来源引用，未做对比实验）" if rec.get("authored_example") else "（来源示例）"
                lines.append(f"- 改写示例{tag}：改写前「{_esc(rec.get('example_before'))}」→ 改写后「{_esc(rec.get('example_after'))}」")
            if rec.get("applicability"):
                lines.append(f"- 适用条件：{_esc(rec.get('applicability'))}")
            if rec.get("counterexample"):
                lines.append(f"- 反例/边界：{_esc(rec.get('counterexample'))}")
        if rec.get("limitations"):
            lines.append(f"- 局限：{_esc(rec.get('limitations'))}")
        if rec.get("alternatives"):
            lines.append(f"- 替代/对照：{_esc(rec.get('alternatives'))}")
        ev = rec.get("evaluation") or {}
        if ev:
            lines.append(f"- 评估明细：相关性 {ev.get('relevance')}；实现/内容强度 {ev.get('implementation_strength')}；"
                         f"维护 {ev.get('maintenance')}；完整性 {ev.get('completeness')}；星标辅助 {ev.get('stars_aux')}；"
                         f"星标 {ev.get('stars')}；最近推送 {ev.get('pushed_at')}；状态 {ev.get('status')}")
            via_bits = []
            for via in ev.get("discovered_via") or []:
                bit = str(via.get("type") or "unknown")
                if via.get("platform"):
                    bit += f"/{via.get('platform')}"
                if via.get("query"):
                    bit += f"：{via.get('query')}"
                elif via.get("parent"):
                    bit += f"：{via.get('parent')}"
                via_bits.append(bit)
            if via_bits:
                lines.append("- 命中路径：" + "；".join(_esc(bit) for bit in via_bits))
            checks = ev.get("constraint_checks") or []
            if checks:
                check_bits = []
                for check in checks:
                    label = _esc(check.get("constraint"))
                    if check.get("matched"):
                        if check.get("kind") == "composite":
                            check_bits.append(f"「{label}」✓（宿主判定 supports；同句原文已核验）")
                        else:
                            check_bits.append(f"「{label}」✓（宿主判定 supports）")
                    elif check.get("kind") == "composite":
                        check_bits.append(f"「{label}」✗（缺少同句组合依据）")
                    else:
                        check_bits.append(f"「{label}」✗（缺失）")
                lines.append("- 条件依据：" + "；".join(check_bits))
        req_rows = rec.get("requirement_evidence") or []
        if req_rows:
            lines.append("- 逐项条件依据：")
            for row in req_rows:
                link = _safe_url(row.get("url"))
                target = f" [来源]({link})" if link else ""
                rationale = f"；宿主理由：{_esc(row.get('rationale'))}" if row.get("rationale") else ""
                lines.append(f"  - 「{_esc(row.get('requirement'))}」：`{_esc(row.get('evidence_id'))}`（{_esc(row.get('kind'))}）{target}：「{_esc(row.get('quote'))}」（宿主判定 {_esc(row.get('decision') or 'supports')}{rationale}）")
        lines.append("- 依据（逐字可定位）：")
        for item in rec.get("evidence") or []:
            link = _safe_url(item.get("url"))
            target = f" [来源]({link})" if link else ""
            lines.append(f"  - `{_esc(item.get('evidence_id'))}`（{_esc(item.get('kind'))}）{target}：「{_esc(item.get('quote'))}」")
        lines.append("")

    lines.append("## 三、待核实与未推荐（含反例）")
    lines.append("")
    if needs:
        lines.append("### 待核实")
        for n in needs:
            post = _safe_url(n.get("post"))
            lines.append(f"- {_esc(n.get('repo') or n.get('name'))}：{_esc(_reason_text(n.get('reason')))}"
                         + (f"（线索：{post}）" if post else ""))
    if insuff:
        lines.append("### 证据不足 / 概念-only / 偏离主题")
        for e in insuff:
            lines.append(f"- {_esc(e.get('repo') or e.get('name'))}：{_esc(e.get('reason'))}")
    if validation.get("citation_issues"):
        lines.append("### 引文问题")
        for issue in validation["citation_issues"]:
            lines.append(f"- {_esc(issue.get('repo'))} `{_esc(issue.get('evidence_id'))}`：{_esc(issue.get('reason'))}")
    if validation.get("requirement_issues"):
        lines.append("### 条件核验问题")
        for issue in validation["requirement_issues"]:
            req = issue.get("requirement") or "—"
            eid = issue.get("evidence_id")
            suffix = f" `{_esc(eid)}`" if eid else ""
            reason = _CONDITION_REASON_TEXT.get(str(issue.get("reason") or ""), issue.get("reason"))
            lines.append(f"- {_esc(issue.get('repo'))} 条件「{_esc(req)}」{suffix}：{_esc(reason)}")
    if validation.get("ownership_issues"):
        lines.append("### 证据归属问题")
        ownership_text = {"missing_source_repo": "证据缺少采集端来源仓库归属，未计入任何仓库的能力依据",
                          "evidence_repo_mismatch": "证据来源仓库与目标仓库不一致，只作线索",
                          "condition_source_repo_missing": "条件引文缺少采集端来源仓库归属，未计入本仓能力依据",
                          "condition_source_repo_mismatch": "条件引文来源仓库与目标仓库不一致，只作线索"}
        for issue in validation["ownership_issues"]:
            label = ownership_text.get(str(issue.get("reason") or ""), str(issue.get("reason") or ""))
            source = f"（来源 `{_esc(issue.get('source_repo'))}`）" if issue.get("source_repo") else ""
            req = f" 条件「{_esc(issue.get('requirement'))}」" if issue.get("requirement") else ""
            lines.append(f"- {_esc(issue.get('repo'))} `{_esc(issue.get('evidence_id'))}`{req}{source}：{_esc(label)}")
    if validation.get("cross_repo_clues"):
        lines.append("### 跨仓线索（不计入本仓能力依据）")
        for clue in validation["cross_repo_clues"]:
            req = f" 条件「{_esc(clue.get('requirement'))}」" if clue.get("requirement") else ""
            lines.append(f"- 目标 `{_esc(clue.get('target_repo'))}`：来源 `{_esc(clue.get('source_repo'))}` 的 "
                         f"`{_esc(clue.get('evidence_id'))}`{req}「{_esc(clue.get('quote'))}」")
    if (not needs and not insuff and not validation.get("citation_issues")
            and not validation.get("requirement_issues")
            and not validation.get("ownership_issues")):
        lines.append("- 无。")
    lines.append("")

    lines.append("## 四、发现路径与覆盖账本")
    lines.append("")
    recall = validation.get("recall") or {}
    lines.append(f"- 候选池 {recall.get('candidate_pool', 0)} 个；发现路径计数：{json.dumps(recall.get('discovery_paths') or {}, ensure_ascii=False)}。")
    expansion = coverage.get("query_expansion") or recall.get("query_expansion") or {}
    if expansion.get("note"):
        lines.append(f"- 检索词补全：{_esc(expansion.get('note'))}")
        terms_used = expansion.get("search_terms_used") or expansion.get("host_terms_used") or []
        if terms_used:
            lines.append("- 已消费显式公开检索词：" + "、".join(_esc(v) for v in terms_used))
        if expansion.get("untranslated_terms"):
            lines.append("- 保留的未翻译原词：" + "、".join(_esc(v) for v in expansion["untranslated_terms"]))
    if recall.get("expansion_skipped"):
        lines.append("- 未扩查的种子：" + "；".join(
            _esc(f"{x.get('repo')}（{x.get('reason')}，核心条件 {x.get('core_matches')}/{x.get('required_core_matches')}）")
            for x in recall["expansion_skipped"]))
    lines.append(f"- 社媒帖子解析 {recall.get('social_posts_parsed', 0)} 条；重复转载去重 {recall.get('social_reposts_deduplicated', 0)} 条；循环/重复节点停止 {recall.get('cycles_stopped', 0)} 次；剪枝偏题分支 {recall.get('pruned_branches', 0)} 个。")
    if recall.get("recommended_low_star") or recall.get("recommended_by_social"):
        lines.append(f"- 低星（≤10）推荐：{', '.join(recall.get('recommended_low_star') or []) or '无'}；经社媒线索推荐：{', '.join(recall.get('recommended_by_social') or []) or '无'}。")
    if recall.get("rejected_high_star_mismatch"):
        lines.append("- 高星但未通过（同名/缺实现/偏题）："
                     + "；".join(f"{x.get('repo')}（★{x.get('stars')}，{x.get('reason')}）" for x in recall["rejected_high_star_mismatch"]))
    if recall.get("concept_only"):
        lines.append("- 只有概念没有实现证据：" + "、".join(recall["concept_only"]))
    if recall.get("missed_reasons"):
        lines.append("- 遗漏/受限原因：" + "；".join(_esc(m) for m in recall["missed_reasons"]))
    lines.append("")
    for rnd in coverage.get("rounds") or []:
        lines.append(f"### 第 {rnd.get('round')} 轮")
        lines.append(f"- 尝试来源：{', '.join(rnd.get('sources_attempted') or []) or '无'}；新增独立项目 {rnd.get('new_independent_count', 0)} 个：{', '.join(rnd.get('new_independent_projects') or []) or '无'}。")
        lines.append(f"- 查询：{len(rnd.get('queries') or [])} 条；成功 {sum(1 for q in rnd.get('queries') or [] if q.get('status') == 'ok')} 条。")
        for q in rnd.get("queries") or []:
            err = f"（{q.get('error_class')}）" if q.get("error_class") else ""
            new_count = len(q.get('new_repos') or []) if isinstance(q.get('new_repos'), list) else int(q.get('new_independent_projects') or 0)
            lines.append(f"  - {q.get('platform')}：`{_esc(q.get('query'))}` → {q.get('status')}{err}，结果 {q.get('results', 0)}，新增 {new_count}")
        if rnd.get("pruned_branches"):
            lines.append("- 剪枝：" + "；".join(f"{x.get('repo')}（{x.get('reason')}）" for x in rnd["pruned_branches"]))
        if rnd.get("next_steps"):
            lines.append("- 下一步：" + "；".join(_esc(s) for s in rnd["next_steps"]))
        lines.append("")

    if history.get("mode") == "followup" and history.get("baseline_ok"):
        lines.append("## 历史项目更新核对")
        lines.append("")
        lines.append("先确认同一批项目、历史时间与材料完整性，再逐一核对当前状态。未变化材料复用旧评估，有变化项目重新评估；重要变化保留上下文，不把删除、行为变化或依赖变化压成一句摘要。")
        lines.append("")
        for item in history.get("repos") or []:
            lines.append(f"- **{_esc(item.get('repo'))}**：{_esc(item.get('status'))}；变化字段：{_esc('、'.join(item.get('changed_fields') or []) or '无')}；"
                         f"复用：{_esc('、'.join(item.get('reused_components') or []) or '无')}"
                         + ("；结论变化" if item.get("conclusion_changed") else "；结论未变") + "。")
            for change in (item.get("important_changes") or [])[:5]:
                lines.append(f"  - {_esc(change.get('change'))}（{_esc(change.get('source') or 'readme')}）：{_esc(change.get('sentence'))}｜上下文：{_esc(change.get('context'))}")
                lines.append("    - 需要结合上下文核对影响，不能只看改动句。")
            if item.get("check_detail"):
                lines.append(f"  - 核对说明：{_esc(item.get('check_detail'))}")
        lines.append("")

    lines.append("## 五、验收边界与方法说明")
    lines.append("")
    lines.append(f"- 验收状态：**{status}**；完成条件：{('；'.join(completion.get('criteria') or []))}")
    lines.append("- 程序校验：逐字引文绑定、实现/内容证据门槛、去重、排序复算；语义解读由宿主撰写，不运行陌生仓库代码。")
    lines.append("- 星标与作者名气不是推荐门槛；低知名度与陌生作者通过机制查询、关系扩展和社媒线索获得独立机会。")
    if gaps:
        lines.append("- 缺口分类：" + "；".join(_esc(f"{g.get('platform')}：{g.get('kind')}（{g.get('error_class') or g.get('detail') or ''}）") for g in gaps))
    for key in ("comparison_notes",):
        if isinstance(validation.get(key), str) and validation.get(key):
            lines.append(f"- 补充说明：{_esc(validation[key])}")
    if report_path:
        lines.append(f"\n详细证据与用量：`{Path(report_path).parent}`（`evidence.json`、`coverage.json`、`ranking.json`、`verification.json`、`usage.json`）。")
    lines.append("")
    return "\n".join(lines)
