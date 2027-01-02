# Changelog

All notable changes to A.I.R (Agent Intelligence Radar) are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versions follow [SemVer](https://semver.org/).

## [0.5.0] — 2027-01-02

**AIR Research 专题调研上线：一句话检索、按需补搜、蒸馏、逐条原链与证据复核、宿主对话交付，并隔离公开检索词与私人背景。** 全部 1,855 项测试通过。真实 Muse VM 与未在隔离环境实测的平台能力仍标待验，不宣称套餐节省。

### Added

- Added `air research` for one-question, multi-source research. It decomposes the question into Chinese/English search terms, product aliases, verified official repositories and communities; runs a first search round on GitHub Issues, X and Reddit; picks one evidence-triggered supplement query per platform; deep-reads representative posts and comments; and writes `manifest.json`, `plan.json`, `rounds/`, `evidence.json`, `coverage.json`, `budget.json`, `synthesis_request.json` and `reproduce.md` to an independent run directory.
- Host-mode validation and rendering: after the host model writes candidate claims in `synthesis.json`, `air research --resume <run_dir> --synthesis <file>` writes the blind review input `claim_review_request.json` (claim, source, original text, quote and context only; no ranking, vote counts or host role hints) and enters `待复核` with zero votes. An independent reviewer writes `claim_review.json` (per-quote `direct_support` / `counterexample` / `background_only` / `insufficient_evidence`, plus `what_it_proves` / `what_it_cannot_prove` and per-claim conclusion/impact strength). `air research --resume <run_dir> --claim-review <claim_review.json>` (or `--validate <run_dir>`) then validates and renders `report.md`, `ranking.json` and `verification.json`. Progress goes to stderr; `--json` keeps stdout parseable.
- Claim-review bindings: every review record is bound to the exact claim (`claim_hash`), evidence id, quote (`quote_hash`), source content (`source_hash`) and quote context (`context_hash` + `location`). Changing a title, key assertion, quote or source invalidates the old review: missing, stale or unlocatable entries never vote and never show `完整通过`. Conflicting valid verdicts on one candidate or conflicting claim-level conclusion/impact assessments never vote and mark the claim `待复核`, independent of record order; identical duplicate records count once. Old synthesis files without a review remain readable with a `待复核` notice. The program verifies bindings, verbatim location, time window, dedupe and counting only; semantic judgments belong to the reviewer and are not claimed as program-proven.
- Comment quotes are checked against the fixed UTC window independently of the post: comments at either inclusive boundary count, while out-of-window or missing/invalid timestamps never vote (the candidate is recorded as a citation issue and remaining valid supports are still counted). Old posts with in-window human replies keep the stricter rule that only the cited in-window reply may be quoted.
- Bounded free execution: per-platform query/read caps, per-post comment cap, total controlled-request and deadline caps, 429 backoff retries, request caching and `--json` stdout/stderr separation. All sources failing is an explicit failure; partial source failure still produces a `部分通过` brief with gaps.
- New GitHub Issues专项 capability: `search_github_issues` (`github_rest_issues` anonymous REST channel, PRs excluded, issue/comment readers keeping created/updated timestamps). The existing repository search action is unchanged. `air discover github-issues` is available for the new action.

### Changed

- X topic-search candidates now keep `conversation_id`, reply target and engagement counts so research can merge threads by conversation root and sample representatives; the `x_post.sh` bridge also returns visible replies separately from the author's thread.
- Reddit browser search results now carry published time, score, comment count, author, subreddit and post id; the bridge accepts subreddit-scoped search URLs with sort/time-window parameters. `discover_account_search` accepts extra per-search parameters without changing other platforms.
- Research ranking now counts only `direct_support` verdicts. Platform coverage counts only platforms with direct-support material (a repost platform without supporting material is not counted); one independent discussion becomes a `single clue`; two or more same-platform threads may rank but are clearly marked single-platform; inferred conclusions/impacts are downgraded and labelled; no valid main ranking yields `证据不足` instead of a full ranking. `synthesis.json` v2 accepts `claim_id` and single-claim wording; legacy `evidence`/`counterexamples` fields are still readable as candidate lists.
- Third-round offline re-review of the frozen 13-item batch (no new search): cumulative token consumption is kept separate from context length (Reddit's 83 reviews / ~7M tokens remains c4; X's 360k-token context and hundreds of calls becomes single clue c13), 70% weekly consumption is not described as exhaustion, and hedged quantities such as “could reveal another 20–30 problems” keep their modality. All 52 candidate review records were rebound or reused with a per-vote old→new comparison in `research-round3-20270101-181500/old_to_new_votes.md`.
- `report.md` now opens with a one-screen summary (`## 一屏摘要`) rendered from the same validation result as `ranking.json`: sample window and per-platform in-window deep-read counts, limitations tailored to the requested sources and product gaps, the main ranking with discussion counts, platforms, single-platform marks and up to two source links per finding, clue/inferred/insufficient/pending counts, and acceptance status with the primary gap. Detailed evidence, counterexamples, methods, coverage and the evidence index follow it; pending or insufficient results never show a stale ranking in the summary.

### Fixed

- Semantic responsibility for composite project requirements now sits with the host. Each `conditions` entry carries `decision` (`supports` / `contradicts` / `needs_verification`) and a short `rationale`; the host judges whether the action, object and limit in the quoted source belong to the same operation. The program only checks verbatim quotes, collector repo ownership, substantive source kind, current (non-roadmap) text, per-requirement completeness and decision binding, and no longer promotes a candidate from word co-occurrence. Missing `decision`, `contradicts`, `needs_verification` or missing requirement evidence all keep a candidate in `needs_verification`; `verification.json` and `report.md` show the host decision and rationale. Retrieval-time keyword pre-screening remains, so a sentence such as “batch resize photos with background removal for one photo at a time” reaches the host, is judged `contradicts`, and never enters recommendations; the photo-frame, cross-sentence and roadmap negatives and the real positive cases remain covered through the full `air research --resume --synthesis` path. The frozen live photo sample copied into the round-5 delivery directory and given host decisions re-validates offline to the same 2 recommendations (`imagine-art/CreativeWorkshop-for-Agents`, `withoutbg/withoutbg-python`), 46 pending and 41 insufficient/off-topic, with zero ownership or requirement issues; the old synthesis without host decisions no longer auto-recommends anything.
- Project evidence ownership is now bound to the collector's `meta.repo` and the normalized target repo (case-insensitive) on ordinary `evidence`, per-requirement `conditions` and the legacy fallback path. Missing attribution (`missing_source_repo`, `condition_source_repo_missing`) or another repo's quote (`evidence_repo_mismatch`, `condition_source_repo_mismatch`) never enters `verified_evidence`/`requirement_evidence`; cross-repo quotes are recorded only as `cross_repo_clues`, a run with any ownership issue cannot be marked `完整通过`, and explicit `conditions` that fail are no longer bypassed by keyword fallback. `verification.json` and `report.md` list ownership issues and cross-repo clues; regressions cover swapping two repos, single-side evidence/condition swaps, missing attribution, casing and legacy fallback.
- Unseen Chinese project questions no longer drop their core function when platform words, spoken framing or generic project nouns are removed. Query construction keeps the target action and object, translates only concept terms, consumes explicitly public `--search-terms` when provided, never extracts search hints from `--background`, and reports missing terms when it cannot; owner/Fork expansion requires the seed to match the core function first. Reports now show actual queries, discovery hit paths and per-constraint evidence, including roadmap-only or negated capability text that must not count as an existing feature. Regression cases cover another domain (`monitor product price changes and email alerts`), explicit public terms, no-host original wording, only-one-condition repos and roadmap/negation false positives.
- Research social discovery routes `douyin` through the dedicated `air.discover.site_search.discover_douyin` channel instead of the login-gated account-search registry (which only supports Zhihu, Xueqiu and Reddit). Candidate URL/title/author/time/metrics/channel fields are mapped without swallowing errors; `_classify_error` prefers an exception's declared error class over earlier channel-attempt text. In an isolated no-bridge profile the branch reports `NEED_CONFIG`, empty queries remain `INPUT_ERROR`, and login/rate-limit/block/platform/empty errors propagate and classify distinctly. Live Douyin with a logged-in bridge was not run and remains unverified.
- Claim-level review counts `direct_support` only when the quote directly supports the same explicit outcome stated by that claim. Synthesis and blind-review instructions now require one verifiable outcome per claim, splitting theme, cause and different consequences into separate entries; a shared theme, cause, another consequence or a mere component fact is `background_only` and cannot accumulate votes across sub-conclusions. Rebuilding the frozen fourth-round q1 batch into 16 single-outcome claims and a fresh 53-candidate review leaves all 43 old review records orphaned with zero votes when paired with the new claims; the new review yields three tied rank-1 claims at 2 discussions (`c2a`, `c1a`, `c3`), 11 single clues and 2 inferred claims, without a preset winner. The program still verifies bindings/location/time/dedupe/counting only; semantic single-outcome judgment remains the host/reviewer's responsibility.
- Composite project requirements keep their action, object and limit instead of letting one known noun stand in for the whole capability. Requirement profiles mark phrases such as “批量去除照片背景” as composite; GitHub queries keep complete public phrases (`"background removal" batch photos offline`) without gluing synonyms into `"photos images"` or `"offline local"`. Candidate evaluation separates relevance from recommendation eligibility: a composite condition must be stated in one continuous sentence covering the known concept and every public action/limit phrase, or the candidate is marked `needs_verification`; generic batch phrasing (`bulk`, `all ... at once`, `many ... at once/a time`, `multiple photos/files`) is recognised only within that same sentence, with negation checks, and unrelated sentences on one physical line are never merged. Host synthesis writes per-requirement `conditions` (`requirement`, `evidence_id`, verbatim `quote`, host `decision` and `rationale`); validation checks coverage, owner binding, substantive source kind, current (non-roadmap) text and decision binding before promoting a candidate (see the semantic-responsibility entry above), and records `requirements`/`requirement_issues` in `verification.json` and readable condition evidence in `report.md`/`answer.md`. On the frozen live material all five former photo candidates (including the photOS frame) downgrade to pending verification and the offline-only synthetic negative is rejected; positive same-sentence and cross-domain `合同扫描件` cases pass. A live isolated anonymous GitHub re-run of the original photo question (30/30 budget: 4 round-1 queries incl. one empty Chinese probe and three 8-result English queries with whole action phrases, plus 6 zero-result expansion queries; 5 repos deep-read, 26 evidence items) ended with 2 recommendations (`imagine-art/CreativeWorkshop-for-Agents`, `withoutbg/withoutbg-python`), 46 pending verification and 41 insufficient/off-topic; OneBox, Box and ComfyUI-RMBG stayed pending because they only prove offline cutout, single-photo removal or unrelated batch segmentation in separate sentences.

### Tests

- Added offline unit and end-to-end tests for research planning (different topics produce different plans), time-window boundaries/timezones/missing dates, old posts with in-window human replies, bot/maintenance/edited-only exclusion, PR exclusion, cross-round duplicates, multiple comments on one thread, cross-platform reposts, non-additive engagement, supplement triggers, quote mismatch/fake IDs/empty evidence, prompt injection escaping, budget exhaustion, 429 bounded retries, 403 no-retry, partial and total source failures, cache reuse and CLI validation.
- Added claim-review regression and generalization tests: tampered conclusion with unchanged quotes gets zero votes and `待复核`; stale claim/quote/source/context bindings and missing records/assessments are rejected; verdicts other than `direct_support` do not vote and missing explanations are rejected; platform coverage ignores unsupported repost platforms; single evidence is a clue and no main ranking is `证据不足`; different-domain offline materials cover negation, homonym, paraphrase, irrelevant true quote, duplicate repost, cross-window comment and conclusion tampering; a valid blind review round-trip renders the brief.
- Added one-screen-summary tests: the summary precedes the detailed evidence, matches the ranking order and counts from the same validation, links source URLs, marks single-platform findings, escapes untrusted titles and unsafe URLs, and hides ranking when pending or insufficient; the offline end-to-end report asserts the same against `ranking.json`.
- Added project/method research on the existing `air research` host workflow (`air.research.discovery_synthesis.v1`): explicit/inferred intent plans (`--plan-only`, `--background`, `--language`, `--exclude`, `--replan`), Chinese theme-preserving queries and hard-constraint checks, multi-path discovery with owner/README/fork/social-alias expansion and dedupe, typed evidence gates, per-round coverage ledger, validated `report.md` and chat-ready `answer.md`. No independent source library, reputation store or long-term memory was added.
- Added bounded history reuse (`--history <prev_run>`): confirms same project type/time/materials, reuses unchanged README/tree/releases, re-evaluates changed/archived repositories, preserves context for removals/behaviour/dependency changes, reports missing/check-failed repos and marks insufficient baselines; “重新全面调研” reopens discovery without confining scope to old candidates. A3 review requests store each source once (728,280 → 240,230 chars on the frozen sample, -67.0%) and `--usage`/`--expand` report observable char/request usage separately from unobservable host tokens.
- Added offline `air research --env-probe`: distinguishes dependencies, optional personal bridge and search/body/comments/subtitles capability, and classifies missing dependency, missing config, login, 403, 429, empty result and timeout without printing commands/keys or inferring a datacenter-IP ban from one 403. Public Reddit archive is attempted before personal bridge and deep reads fall back to the public archive when the bridge is unavailable; personal bridge remains optional.
- Added tests for Chinese meeting/contract/plant/face project queries (theme kept, fitting project found, high-star partial repos rejected with missing constraints), synonym rewrites, removed hard constraints, direct repository lookup, generic-only queries, owner/fork/social discovery, budget-prioritized deep reads, methods not requiring a file tree, truncated-link rejection, unchanged/changed/archived/missing/failed/fresh-full history, and environment/probe taxonomy. Full test count and live acceptance boundaries are recorded in the fourth-round acceptance directory.
- Added focused regression tests for the fourth-round rework: Douyin uses `discover_douyin` with a fake channel and maps every candidate field; isolated missing bridge is `NEED_CONFIG`, empty input is `INPUT_ERROR`, and declared config/login/rate-limit/block/empty errors propagate without being mislabeled by an earlier attempt; declared last-error classification wins over mixed attempt text. Claim tests assert the new single-outcome wording in synthesis/review instructions, that cross-outcome quotes only count when directly supporting the same result, and that splitting a composite claim rejects all old review records as orphans until a fresh review is bound.
- Live fourth-round acceptance (2027-01-01, isolated config, no paid providers or config changes): question 1 re-ran offline on the frozen 13-item batch (`完整通过`, 5 ranked / 8 single clues) and then ran live in the fixed UTC window 2026-12-25T13:45:44Z–2027-01-01T13:45:44Z (38/80 controlled requests, 14 deep reads across GitHub/X/Reddit, 3 supplement queries, 0 search failures; after 43 candidate claim reviews: `完整通过`, 3 ranked, 5 single clues, 1 inferred, 0 pending). Questions 2 and 3 ran live in the bridge-disabled isolated profile: question 2 returned 2 recommendations out of 86 candidates (65 pending verification, 19 insufficient/off-topic; Reddit `NEED_CONFIG`, Douyin `INPUT_ERROR`), question 3 returned 3 methods out of 40 candidates (34 pending, 3 insufficient; Reddit `NEED_CONFIG`), both `部分完成`; coding/writing backgrounds were compared offline with `--plan-only`. The real Muse VM remains unverified. Artifacts, usage comparison, test logs and the unverified list are under the fourth-round acceptance directory.
- Discovery validation now carries pre-synthesis exclusions (off-topic branches, concept-only lists, insufficient content) into `insufficient`, so `ranking.json`, `report.md` and `answer.md` report the same candidate-pool counts as retrieval (e.g., 2 recommendations / 65 pending verification / 19 insufficient) instead of showing zero insufficient; a regression test covers deduplication when host validation already rejected the same repository.
- Private `--background` text is completely isolated from outbound search requests. It is never tokenized, translated, scanned for `检索词：`/`关键词：`/`query terms:` markers or appended to queries; marker prose inside background is treated as private text. Public terms must come from the separate `--search-terms "term1, term2"` field (repeatable, at most 8 short terms); old usage migrates by moving only the intended words into that field, and legacy saved plans replay without mining their background. `coverage.query_expansion` records `explicit_search_terms` / `search_terms_used` / `private_background_excluded`, and a defence-in-depth scrub guard covers first-round, social, alias, relaxed, supplement, replanned and resumed queries. Offline fake-backend tests cover old marker wording, mixed and newline private notes, explicit search terms, legacy plan replay, pain-point queries and replanned runs, asserting zero private marker leakage while explicit public terms enter the correct queries.

## [0.4.8] — 2026-12-28

**Telegram, news discovery, Zhihu auto-pick and evidence-based distillation.** All 1,722 tests passed. See the [channel verification notes](docs/channel-status.md#t1-x-公开串文与长文) for live results and limitations.

### Discovery and fetching

- X threads now follow nested long-form quotes, support `--no-x-replies`, and retry a missing Article body via the registered FxTwitter mirror. `air doctor --fragile` alerts on either unavailable endpoint or malformed payload. Based on the existing [muse-tan](https://github.com/nyanshiba/muse-tan) integration (MIT).
- Added anonymous Telegram channel and exact-message reading (`telegram_public`), with `fetch --limit 1..20`, `doctor`, `distill` and URL-only pipeline support.
- Wired free GDELT DOC 2.0 article discovery into `discover`, `search` and both pipeline modes. Pure discovery now honors `--sources` as well as auto-pick.
- Added Google News RSS and bidirectional failover for `news`. Single-provider names pin discovery. Google intermediary links stay excerpt-only and are excluded from full-body distillation.
- Zhihu now feeds pipeline discovery and auto-pick, preserving summary fallbacks. Implicit all-source searches skip the quota-limited official endpoint. Explicit selection can use it. `doctor` remains configuration-only for both official searches.

### Distillation, time windows and test isolation

- Added editable Markdown profiles for news, technical analysis, finance and creative research. Pipeline ranking uses the configured signal weights. Distillation scores each section against a verified source excerpt.
- Distillation now links related local archives, marks bounded sentence-level changes and skips repeat model calls for identical complete inputs and recipes. `--library` and `--topic` also work with `--prepare` and pipeline archives.
- `pipeline --days N` produces a dated, multi-source Markdown report. A shared UTC window filters results before merging or auto-pick. Explicit `--top 1` is now respected.
- Tightened offline tests for the expanded registry and X attempt traces. Tests isolate provider settings and per-channel browser commands, reject unintended socket access, and avoid probing external tools and the system keychain.

### Browser channels

- Normalized Douban subject and Liepin job links before calling the browser bridge. Douban detail probes skip unrelated search hits.
- Verified the existing Maimai login requirement offline for both search and detail. No live account check was performed.

### Packaging

- Aligned the Python package version with the distribution metadata and added a regression check.

## [0.4.7] — 2026-12-23

**Theme: X Article full-text reconstruction via `fxtwitter` blocks and non-silent `x_thread` syndication 403 diagnostics.** Verified on 2026-12-23: `pytest` → **1594 passed** (0 failed, 0 skipped).

### Fixed

- **X Article full-text extraction via `fxtwitter` mirror (`air/fetch/x_post.py`, `air/pipeline.py`)**:
  - When `tweet.article.content.blocks` is present (confirmed on `fxtwitter`; `vxtwitter` returns preview-only), AIR now reconstructs full Markdown article bodies (H1–H3 headings, unordered/ordered lists, blockquotes, fenced code blocks), merges with the carrying post text, and propagates `text_source="fxtwitter_article_blocks"` and completeness `diagnostics` into `manifest.json` and distillation provenance.
  - `x.com/i/article/<id>` short URLs without a carrying post now return an actionable error directing callers to pass the carrying tweet URL (`https://x.com/<handle>/status/<id>`).
- **Non-silent `x_thread` syndication HTTP 403 diagnostics (`air/fetch/x_thread.py`, `air/adapters.py`)**:
  - When `cdn.syndication.twimg.com` returns HTTP 403 (egress blocked), `fetch_x_thread` now raises `PLATFORM_BLOCKED` with `diagnostics={"syndication_http_status": 403}` instead of masking it as `EMPTY_RESULT: start_post_unavailable`, and `air doctor` (`x_thread_syndication`) honestly reports `PLATFORM_BLOCKED` noting that `x_fxtwitter` remains available.

## [0.4.6] — 2026-12-23

**Theme: Multi-source candidate merging/deduplication, explainable 5-signal quality ranking, and auto-pick full-text fetching with diversity & attempt ceiling.** Verified on 2026-12-23: `pytest` → **1588 passed** (0 failed, 0 skipped).

### Added

- **Multi-source candidate merging & explainable ranking (`air/ranking.py`)**:
  - `merge_and_dedupe`: canonicalizes URLs across scheme/`www.`/`mobile.`/`twitter→x`/`m.weibo.cn`/`static.tieba` and UTM variants, keeping one representative per post with the ordered `sources` channel list, longest cross-source `snippet`, and highest-credibility native channel.
  - `score_candidate`: transparent 0–100 score across 5 dimensions — title/snippet relevance (0–30), snippet length (0–20), freshness (0–20), source credibility + multi-source corroboration (0–20), and engagement (0–10) — writing `score` and `score_reasons` onto `Candidate`, `air search` listings, `manifest.json`, and distilled Markdown frontmatter.
- **Auto-pick full-text fetching with failover & ceiling (`air/ranking.py`, `air/pipeline.py`, `air/__main__.py`)**:
  - `pick_and_fetch` & `discover_and_autopick` (`air pipeline --source all --auto-pick [--top 3] [--pick-strategy diversity|score] [--max-per-platform 2] [--max-attempts N] [--sources ...] [--distill]`): defaults to platform `diversity` (max 2 per platform before relaxing), advances automatically on fetch failure, preserves unfetchable items as `excerpt_only=True` in `excerpt_fallbacks` (never discarded), and enforces a hard `max_attempts` ceiling (default `max(top * 3, 8)`) with `hit_max_attempts` recorded in `stats`.
  - Wired missing `zhihu` platform branch in `fetch_candidate` so auto-picked Zhihu questions/articles fetch directly through `fetch_zhihu`.

## [0.4.5] — 2026-12-23

**Theme: Keenable Chinese multi-platform discovery fallback, X search Tavily+Keenable legs, zero-quota Zhihu/Keenable `doctor` probes, and Douyin streaming transcription.** Verified on 2026-12-23: `pytest` → **1582 passed** (0 failed, 0 skipped).

### Added

- **Keenable native discovery fallback (`air/discover/keenable.py`, `keenable_search`)**:
  - Pure Python standard-library channel (`POST https://api.keenable.ai/v1/search` with `keenable_api_key` / `keenable_api_key_2` dual-key rotation and automatic failover; falls back to the keyless public pool `POST /v1/search/public` + `X-Keenable-Title` when no key is configured).
  - Wired at the tail of 7 platform search chains (`search_xhs`, `search_douyin`, `search_weibo`, `search_zhihu`, `search_douban`, `search_tieba`, `search_bilibili`) with 30-minute short cooldown (`cooldown_hours: 0.5`) and 15s fast-skip timeout.
  - Candidates explicitly carry `index_only=true`, `source="keenable"`, and preserved snippets; Xiaohongshu candidates carry `excerpt_only=true` noting that full-body reading still requires a logged-in browser bridge; mobile/static index URLs (`m.douban.com`, `static.tieba.baidu.com`) are normalized to AIR fetchable URLs.
- **X public search primary & secondary index legs (`air/discover/x_public.py`)**:
  - Upgraded `x_public_search` engine order to `tavily` (dual-key rotation, skipped if unconfigured) → `keenable` → `duckduckgo` → `bing` (Exa excluded).
- **Douyin distillation streaming transcription & Groq long-audio chunking**:
  - Wired `douyin_share` into `air distill` transcription, added `ffmpeg` protocol-whitelisted 32k audio extraction, automatic 10-minute Groq ASR chunking, and full error propagation.

### Changed

- **Zero-quota `doctor` probes for Zhihu & Keenable (`air/adapters.py`)**:
  - `zhihu_open_api` and `zhihu_global_search` probes now perform zero-quota `ZHIHU_OPEN_SECRET` configuration checks instead of firing live search queries that burn Zhihu's tight free quota.
  - `keenable_search` and `x_public_search` probes likewise perform zero-quota readiness checks.

## [0.4.4] — 2026-12-22

**Theme: Zhihu column (`zhuanlan.zhihu.com`) routing fix and native pure-Python X public search & comments (removing external `muse-xkit` subprocess dependency).** Verified on 2026-12-22: `pytest` → **1569 passed** (0 failed, 0 skipped).

### Changed

- **Native pure-Python X guest search & paginated comments (`air/discover/x_public.py`)**: removed the external `muse-xkit` subprocess wrapper (`air/discover/x_xkit.py`, `AIR_XKIT_CMD`, `xkit_status`) and implemented both channels natively in Python standard library with zero external CLI dependencies:
  - `x_public_search` (in `search_x_topic`, 30-min cooldown): guest index-based X discovery across public search engines (DuckDuckGo HTML / Bing `site:x.com`), preserving `index_only=true` and `[长文仅预览]` tagging for `/article/` links (opt-out via `AIR_X_PUBLIC_SEARCH=0`).
  - `x_public_comments` (in `fetch_x_comments`, 30-min cooldown): paginated replies via rotating public Nitter instances (configurable via `AIR_X_NITTER_INSTANCES`), enforcing page/count caps, root-post deduplication, and explicit `possibly_incomplete` reporting.
- **README streamlining**: removed external `muse-xkit` subprocess documentation and focused optional rendering section on Lightpanda.

### Fixed

- **Zhihu column URL routing (`zhuanlan.zhihu.com/p/<id>`)**: fixed a routing fall-through where `zhuanlan.zhihu.com/p/<id>` missed `kind_for_zhihu` and fell into the trailing `fetch_x_post` fallback. `air/fetch/zhihu.py` now recognizes `zhuanlan.zhihu.com/p/<id>` as `kind="article"` (keeping `www.zhihu.com/question/<id>` as `kind="question"`), and `examples/browser_bridge/zhihu_guest.sh` whitelists column URLs with column DOM title/body fallbacks. Verified end-to-end on real column articles.

## [0.4.3] — 2026-12-22

**Theme: Phase-1 distillation expansion (5 platforms), Zhihu Open API alignment & global search, and `read_web` double-failure diagnostics.** Verified on 2026-12-22: `pytest` → **1564 passed** (0 failed, 0 skipped).

### Added

- **Phase-1 distillation expansion (`air distill <url>`) for 5 platforms**: Reddit (`reddit_post_arctic_shift`), Hacker News (`hn_firebase_item`), Baidu Tieba (`tieba_post`), Bluesky (`bsky_post`), and V2EX (`v2ex_direct` / `v2ex_proxy`). Wired missing `v2ex` and `tieba` branches + `text_source` propagation in `air/pipeline.py` (`fetch_candidate`), updated bilingual READMEs and `docs/channel-status.md`, and verified all 5 platforms end-to-end.
- **Zhihu Open Platform global web search (`search_zhihu_global` / `zhihu_global_search`)**: new discovery channel calling `https://developer.zhihu.com/api/v1/content/global_search` (up to 20 results/query, uppercase `Query`/`Count`, `X-Request-Timestamp` header, `Code` + `Data.Items[]` parsing and business error mapping, shared `ZHIHU_OPEN_SECRET`) as a Chinese web discovery supplement.

### Fixed

- **Zhihu Open Platform site search alignment (`zhihu_open_api`)**: fixed 4 mismatches against official `developer.zhihu.com/docs` — endpoint moved from `openapi.zhihu.com/openapi/search/global` to `developer.zhihu.com/api/v1/content/zhihu_search`, query parameters capitalized (`Query`/`Count`), added Unix-seconds `X-Request-Timestamp` header, and switched response handling to check business `Code != 0` first (mapping auth/quota/other errors instead of false `EMPTY_RESULT`) and parse uppercase `Data.Items[]` fields with UTM stripping and honest missing-URL annotation.
- **`read_web` double-failure error reporting**: when both `generic_http` and the `lightpanda_fetch` middle tier fail, the raised `PipelineError` now preserves the primary error class while appending `| lightpanda_middle_tier: ...` so both failure causes remain visible.
- **Hermetic X topic tests on xkit-installed hosts**: added module-level `autouse` isolation in `tests/air/test_s6_x_topic_wiring.py` and `tests/air/test_x_topic.py` so browser-channel error-class tests remain hermetic even when `xkit` is installed.

## [0.4.2] — 2026-12-21

**Theme: maintenance debt cleanup (Batch A), Supadata quota-saving order, Reddit archive post body, X external subprocess search/comments (`muse-xkit`), and Lightpanda JS-rendering middle tier.** Scope boundary: includes Batch A's 6 items + optional external subprocess integrations for `muse-xkit` (MIT) and `Lightpanda` (AGPL-3.0); neither tool's source or binary is vendored or bundled into this repository. Verified on 2026-12-21: `pytest` → **1551 passed** (0 failed, 0 skipped).

### Added

- **Per-channel circuit-breaker cooldown (`air/registry.py`)**: channels may declare an optional `cooldown_hours` override (e.g., `0.5` for 30-minute cooldown on volatile index channels) instead of inheriting the global 6-hour default.
- **X guest index search & paginated comments via `muse-xkit` (MIT, external subprocess)**:
  - `x_xkit_search` appended after `x_topic_ego` in `search_x_topic` (30-min cooldown, index-only/non-realtime; keyed legs Tavily/Exa/Grok stripped by default; `/article/` links tagged `[长文仅预览]` with `needs_browser=true`; `AIR_XKIT_CMD` or `PATH`).
  - New action `fetch_x_comments` (`x_xkit_comments`) with page/count caps, root-post deduplication, and explicit `possibly_incomplete` / `completeness_note` reporting.
  - New `xkit_status` doctor probe surfacing per-leg health (`OK`/`DOWN`/`SKIP`) and reporting `NEED_CONFIG` with install instructions when absent.
- **Lightpanda lightweight JS-rendering middle tier (`read_web` → `lightpanda_fetch`, AGPL-3.0 external binary)**:
  - Sits between `generic_http` and live browser; triggered only on short HTTP text or JS shell signatures; validates `200 <= http_status < 400` and meaningful text gain, falls back from `--strip-mode clutter` to full dump once before giving up, and skips configurable skip-list hosts (`juejin.cn`, `sspai.com`, `bilibili.com`, extendable via `AIR_LIGHTPANDA_SKIP_HOSTS`).
  - Optional binary (`PATH` / `AIR_LIGHTPANDA_BIN`); absent binary honestly stays on HTTP and reports `NEED_CONFIG` in `air doctor`.
- **Reddit archive post body channel (`reddit_post_arctic_shift`)**:
  - Added `fetch_reddit_post_arctic_shift` using Arctic Shift `GET /api/posts/ids?ids=<id>` and placed it first in `fetch_reddit_post` (`reddit_post_arctic_shift` → `reddit_post_json` → `reddit_post_browser`), wired into `air/pipeline.py` (`fetch_candidate` & `text_source` propagation).
  - Clearly marked as historical archive retrieval (`archive_only=true`, `freshness="archive"`, `air doctor` reports `historical/non-realtime`).
  - Link posts with empty `selftext` honestly return title + external URL (`text_source="arctic_shift_link"`); missing/unindexed posts raise `EMPTY_RESULT`.

### Changed

- **Supadata quota saving (`to_transcript(prefer="auto")`)**:
  - Free subtitle chain now runs first (`yt-dlp` subtitle → Invidious subtitle), followed by Supadata API only when free subtitles are absent/unavailable, and finally audio download + ASR (`yt-dlp` audio → Invidious audio).
  - Supadata quota/limit errors (`402`/`429`/`quota`/`Limit Exceeded`) are classified as `reason_code="quota"`, recorded in `attempts`, and immediately fall through to audio ASR without retrying.
  - `manifest.provenance.text_source` continues to record the actual winning leg (`subtitle`, `subtitle-invidious`, `supadata`, `asr/<model>`).

### Fixed

- **Hermetic Weibo 432 test**: `tests/air/test_v4_weibo_visitor.py` (`test_http_432_maps_to_rate_limited`) now stubs proxy/TLS helpers so it remains hermetic on hosts running a local HTTP relay (`127.0.0.1:8888`), plus a dedicated test covering the `build_opener` proxy path.
- **Chunking truncation flag (`split_for_distill`)**: dropped whitespace-only chunks are no longer counted toward `truncated_chars`, preventing false-positive `truncated_for_distill = true` when no non-empty chunk was dropped.
- **Absolute search artifact paths (`air/search.py`)**: `run_dir` is now `.resolve()`d in both `run_search` and `write_search_artifacts` so `artifacts.markdown` and `artifacts.json` always report absolute paths.

### Closed / Retired Items

- **Previously tracked "1 skipped test"**: verified resolved — full suite runs with `0 skipped` (`1551 passed`).
- **Previously tracked "fake keys in tests triggering secret scans"**: verified resolved — tests use `<redacted>` / synthetic placeholders and `test_credential_gitgrep.py` passes with 0 hits.

## [0.4.1] — 2026-12-16

**Theme: VM/headless wiring fixes for YouTube Supadata fallback, `ed` tool resolution, and Weibo guest proxy/relay detection.**

### Fixed

- **YouTube subtitle-empty fallback now prefers Supadata (`prefer="auto"`)**:
  - `air/pipeline.py` (`fetch_candidate` YouTube branch) switched from `prefer="audio"` to `prefer="auto"` so `to_transcript` tries Supadata first before downloading audio for ASR.
  - Kept `to_transcript`'s internal step order intact (no signature change): when `SUPADATA_API_KEY` is set, Supadata returns immediately on step 1 with zero extra probes; when absent or failing, `ed`'s multi-language subtitle check acts as a lightweight supplement before falling back to audio download + ASR. Bilibili remains on its existing path (unsupported by Supadata).
  - Live verified: `air distill --prepare https://www.youtube.com/watch?v=q2aDjnCtiYA` → `fetch_channel="ed_transcript"`, `text_source="supadata"` (16,305 chars).
- **`everything_distill` tool lookup now checks `sys.executable`'s directory**:
  - `everything_distill/ingest/video.py` (`_tool`) now falls back to `os.path.dirname(os.path.abspath(sys.executable))` when `shutil.which` returns `None`, and all `yt-dlp` / `ffmpeg` subprocess calls (plus `--ffmpeg-location`) use the resolved absolute path.
  - Prevents false `NEED_CONFIG` / `missing_tool` when invoking `.venv/bin/air` with a `PATH` that does not include the virtualenv `bin` directory.
- **Weibo guest visitor channel proxy/relay resolution (`weibo_visitor_http`)**:
  - `_resolve_proxy` now resolves in order: `params["proxy"]` → `AIR_WEIBO_PROXY` → `AIR_BROWSER_PROXY` / `[browser].proxy` → listening local HTTP relay (`127.0.0.1:8888`, 200 ms probe) → `HTTPS_PROXY`/`HTTP_PROXY` → direct.
  - Also fixed `_ignore_https_errors` to read `air.bridge.config.resolve_ignore_https_errors()` properly.
  - Avoids triggering the 6-hour cooldown on headless/sandbox VMs where default egress `HTTPS_PROXY` fails Chromium tunneling while a local HTTP relay is running. Note: on sandbox VMs, the Weibo visitor channel relies on that local relay; after migrating or rebuilding a VM, restore the relay (or set `[browser].proxy`) before running `air doctor --action search_weibo`.

## [0.4.0] — 2026-12-16

**Theme: three new search channels + video-link direct distillation wiring + gateway model verification in `air doctor`.**

### Added

- **Reddit · Arctic Shift archive channel (`reddit_arctic_shift`, `reddit_comments_arctic_shift`)**:
  - Credential-free, proxy-free historical archive search (`/api/posts/search`) and comment tree fetch (`/api/comments/tree`) backed by Arctic Shift.
  - Explicitly positioned as **historical/archive search (non-realtime)** (`archive_only=true`, `freshness="archive"`). Supports `r/<subreddit> <keyword>`, `subreddit:<sub>`, `after:YYYY-MM-DD`, `before:YYYY-MM-DD`, or `AIR_REDDIT_SUBREDDIT`; defaults to a 7-day `after` window on title queries to reduce timeout risk.
  - On busy subreddits (e.g. `r/LocalLLaMA`) returning HTTP 422 (`Timeout. Maybe slow down a bit`), reports `TIMEOUT` with explicit downgrade guidance (narrow `after:` window, choose a smaller subreddit, or fall back to the `reddit_search` browser bridge).
  - Live regression verified (2026-12-16): keyword search (`r/LLMDevs agent` → 3 posts), comment tree fetch (3 comments, `archive_only=true`), and 422 timeout downgrade (`r/LocalLLaMA`).
- **Weibo · guest visitor search channel (`weibo_visitor_http`, crawl4weibo route)**:
  - Headless Playwright opens `m.weibo.cn` with `wait_until="domcontentloaded"` (avoiding `networkidle` hangs caused by persistent connections) to mint in-memory TTL-cached guest cookies, then queries `m.weibo.cn/api/container/getIndex` directly without login.
  - Respects `[browser].ignore_https_errors` / `AIR_BROWSER_IGNORE_HTTPS_ERRORS` and proxy env vars; automatically re-mints cookies once on `ok=-100` (raising `PLATFORM_BLOCKED` if still rejected) and maps HTTP 432 / `errno=432` to `RATE_LIMITED`.
  - Placed ahead of `weibo_guest` in `search_weibo`. High-frequency stability test (2026-12-16, 25 consecutive queries at 500 ms interval): 23/25 returned ~15 posts each (avg 1.04 s, 0 HTTP 432, 0 `-100`); 2 queries returned empty guest cards (`EMPTY_RESULT`). Guest route completeness is explicitly documented as bounded by Weibo's guest search view.
- **Zhihu · official open platform skeleton (`zhihu_open_api`)**:
  - Credential-gated channel (`ZHIHU_OPEN_SECRET` or `[credentials].zhihu_open_secret` in `~/.config/air/config.toml`) targeting `developer.zhihu.com`, placed ahead of `zhihu_search` in `search_zhihu`.
  - Fails loudly with `NEED_CREDENTIAL` (and `missing_credential` in `air doctor`) when unconfigured; caps `count` at 10 (known platform limits: max 10 items/query, non-paginated, summary-oriented).
- **`air doctor` gateway model existence check (`check_distill_model` / `distill_model_probe`)**:
  - When an external `[distill].model` / `AIR_DISTILL_MODEL` is configured, queries `{base_url}/models` and verifies the model actually exists on the gateway; missing models now report `NEED_CONFIG` pointing at `config.toml` / `AIR_DISTILL_MODEL` instead of surfacing as a runtime HTTP 404.
  - Zero-config host mode (no external distill model configured) reports `ok` cleanly.

### Fixed

- **Video-link direct distillation & fetch wiring (Bilibili / YouTube)**:
  - Added `bilibili` and `youtube` routes to `FETCH_ROUTES` (reusing `everything_distill.ingest.video.PLATFORM_HINTS` / `platform_of`, excluding `space.bilibili.com`) backed by `fetch_video` (`ed_transcript` → `to_transcript` subtitle-to-ASR pipeline).
  - `air distill <video_url>` and `air fetch <video_url>` no longer fall through to `generic_http` or the trailing `x` fallback.
  - `fetch_candidate` now handles `bilibili` via `ed_transcript`, chains YouTube `fetch_subtitle` `EMPTY_RESULT` failures into `ed_transcript` (`prefer="audio"` ASR fallback), and propagates `text_source` into `distill` provenance and `manifest.json`.
  - Live end-to-end verified (2026-12-16): Bilibili `air fetch` & `air distill --prepare` (`ed_transcript`, `text_source="asr/whisper-large-v3-turbo"`), and YouTube captioned `air distill --prepare` (`invidious_subtitle`, `text_source="subtitle-invidious"`); YouTube captionless → ASR chain was verified to enter `fetch_video/ed_transcript` live, while actual audio download was blocked by YouTube bot-check on the test egress (covered by offline contract tests in `tests/air/test_v4_video_wiring.py`).
- **Removed hardcoded `/opt/homebrew/bin/yt-dlp` fallback (B4)**: `_fetch_subtitle`, `ytdlp_search`, and `ytdlp_subtitle` now resolve `yt-dlp` via `shutil.which("yt-dlp")` or beside `sys.executable`, raising `FileNotFoundError` when absent.
- **Excluded `.venv` from repo-wide symbol scan test (C2)**: `tests/air/test_fix3_tails.py::test_removed_source_map_symbol_is_gone_from_repo` now scans tracked `*.py` files via `git ls-files` instead of grepping `.venv`.

### Documentation

- Documented headless/VM environment boundaries for login-gated Douyin/Xiaohongshu search channels in `docs/channel-status.md` (existing browser bridge scripts already work over the built-in Playwright/CDP runtime without external adapters; login session limits in headless VMs are environment constraints, not missing channel code).

## [0.3.2] — 2026-12-08

**Theme: Linux/non-macOS compatibility & sandboxed bridge ergonomics.** Verified on 2026-12-08: `pytest` → **1484 passed**.

### Added

- **Opt-in `[browser].ignore_https_errors` / `AIR_BROWSER_IGNORE_HTTPS_ERRORS`** (default `false`) for Playwright bridge sessions running behind sandbox or corporate MITM proxies with custom CAs.

### Fixed

- **`air doctor` no longer crashes on Linux/Windows** when the macOS `security` CLI is absent: `KeychainBackend.get/list/delete` now treat a missing keychain binary as "no stored credential" (`NEED_CREDENTIAL`) instead of aborting the whole health report.
- **YouTube `yt-dlp` lookup on non-macOS** no longer falls back to `/opt/homebrew/bin/yt-dlp` when `yt-dlp` is absent from `PATH`; it raises a clear `FileNotFoundError` so the chain falls back to Invidious cleanly.
- **Portable `stat` flags in `tests/air/test_bridge_scripts.py`** (`-f %Lp` on macOS, `-c %a` on Linux) so the full test suite passes cleanly on GNU/Linux.

### Changed

- **Reddit documentation & registry wording** updated to reflect Reddit's policy shutdown of anonymous `.json` / public RSS endpoints rather than attributing HTTP 403 solely to IP blocking.

## [0.3.1] — 2026-12-07

**Theme: close the coverage gap against MediaCrawler / Agent Reach.** Every capability those tools carried that A.I.R lacked is now filled in — two whole platforms (Kuaishou, Tieba), the missing V2EX node browser, Reddit post + comments, and the "comments (incl. replies) + creator home" pair on the five platforms that already existed. Nothing new is a black box: what cannot be fetched without a login says so, what a data-center IP cannot reach is written down with the upstream response attached.

Verified on 2026-12-07 (macOS, Python 3.12, browser bridge configured, residential egress for Reddit): `pytest` → **1478 passed**; registry → **67 actions / 83 channels**. Guest-first Kuaishou / Tieba search, V2EX nodes and Reddit (via the browser channel) all returned real samples.

### Added

- **Two new platforms, guest-first.** Kuaishou — `search_kuaishou`, `search_kuaishou_hot`, `fetch_kuaishou_detail`, `fetch_kuaishou_comments`, `fetch_kuaishou_creator` (guest-first browser bridge; search / creator / 2nd-level comments are login-walled and report `NEED_CREDENTIAL` honestly). Baidu Tieba — `search_tieba` (guest mobile JSON, 1 HTTP request), `fetch_tieba_post`, `fetch_tieba_comments` (browser bridge reads the page's own `page_pc`; direct `/p/<tid>` is blocked by Baidu's security check).
- **V2EX node browsing** `fetch_v2ex_node`: node info + topic list over the official public API, `v2ex_direct → v2ex_proxy` fallback. The existing hot-list and topic+replies channels are unchanged.
- **Reddit post + comments** `fetch_reddit_post`, `fetch_reddit_comments`: a browser channel that reads `shreddit-post` / `shreddit-comment` from the DOM, plus a JSON route gated on `AIR_REDDIT_PROXY`. Reddit's `.json` endpoint rejects non-browser request fingerprints even on a residential IP, so the browser channel is the working path; a data-center egress is blocked outright.
- **"Comments (incl. replies) + creator home" as standalone actions** on 微博 / 知乎 / B站 / 抖音 / 小红书 — 10 new actions, each usable on its own, separate from detail. Guest-inaccessible levels are marked `login_limited` with both the total and the visible count rather than a fake empty list.
- **Douyin image albums + guest share channel.** `/note/<id>` and `v.douyin.com/...` short links are now recognized; `douyin_share` returns video and image-album forms uniformly (caption into `text`, image group into `media.images`, video url in `media.video_urls`). Image captions flow into the existing chunk/distill path.
- **X keyword search over a stored cookie** `search_x_keyword_cookie` (channel `x_graphql_search`): direct SearchTimeline GraphQL from the `air.cred` X cookie. Implemented and covered by offline tests; the stored cookie is currently rejected upstream (X now requires `x-client-transaction-id` request signing), so it reports `NEED_CREDENTIAL`. The robust X search path stays `search_x_topic` (browser interception of the page's own SearchTimeline).
- **Search scope.** Tieba and Reddit are wired into `air search --sources all`; the comments / creator pair is deliberately excluded from `all` and stays an explicit per-action call.

### Fixed

- **Douyin links no longer fall back to `generic_http`.** An unsupported / unrecognized Douyin URL now raises an explicit error instead of fetching the JS shell and returning "Please wait..." as if it were content (the 14-character incident). Any Douyin URL that has no usable channel errors clearly.
- **Credential-scan test now covers non-ASCII filenames.** `git ls-files` octal-quotes Chinese filenames and `git grep -- <quoted>` silently skipped them, so credential-looking strings in Chinese-named docs were never scanned; the scan now uses `-z` NUL-separated paths.

### Changed

- `--sources all` grows Tieba + Reddit.
- Registry: **67 actions / 83 channels**.

## [0.2.0] — 2026-12-04

**Theme: every channel reaches a conclusion.** This release is not "everything works" — it is "nothing is a black box". All 41 registered channels now carry a conclusion, and all but the two credential-gated ones carry a real probe (`supadata_transcript` / `groq_asr` are gated on `needs:` instead, so they report `needs_credential` and never `no_probe`). What cannot be delivered is written down with the upstream response attached.

Verified on 2026-12-04 (macOS, Python 3.12, browser bridge configured): `air doctor --probe-credentials` → **41 rows: 38 `ok` / 3 `needs_credential` / 0 `no_probe` / 0 `upstream_broken`**; `pytest` → **1157 passed, 1 skipped**.

### Added

- **`air/browser/` — shared browser/login layer.** One profile per platform (`~/.air/browser-profiles/<platform>`), `air login <platform>`, `is_logged_in(platform)` with per-platform criteria, `AIR_BROWSER_HEADLESS` headless switch, external bridge via `AIR_BRIDGE_CMD` / `AIR_BRIDGE_BIN`, and throttling (≤2 per platform, ≤4 global). Detectors for X, RedNote (Xiaohongshu), Douyin, BOSS Zhipin, LinkedIn, Facebook, Instagram. Never fills forms, never reads cookie values, never logs in on your behalf.
- **`air login` two explicit modes.** Auto-detect (X / Xiaohongshu / Douyin / BOSS Zhipin — calibrated) and confirm-only (Zhihu / Xueqiu / Reddit / Weibo / Bilibili / GitHub — no criteria, it just opens the login page and waits for you). In a non-interactive environment it fails fast with `INPUT_ERROR` instead of hanging.
- **Four new platforms, 7 new channels:** LinkedIn (`search_linkedin` / `fetch_linkedin_job`, anonymous public HTTP), Facebook (`search_facebook` public directory / `fetch_facebook_page`), Instagram (`fetch_instagram_page`), BOSS Zhipin (`search_boss` / `fetch_boss_job`, login required). Platform coverage: 14 → 18.
- **Probes for all previously unprobed channels.** 21 `no_probe` channels (12 pure-HTTP / guest + 8 browser + the credential-gated ones) now report a real status. `no_probe` is 0.
- **`docs/channel-status.md`** — the measurement ledger: per-channel conclusion, probe, command, output summary and date, plus the 18-platform matrix and the login-requirement matrix.
- **`examples/browser_bridge/`** — reference bridge scripts for every browser channel (X post/timeline/topic search, Xiaohongshu, Douyin session/detail, Zhihu guest, Weibo guest/detail, account search for Zhihu/Xueqiu/Reddit, Facebook, Instagram, BOSS job/search). The bridge protocol stays a tiny stdin-JS / stdout-JSON contract.
- Regression tests for the login layer (4 offline contracts), the confirm-only downgrade, and the BOSS channel (25 offline contracts).

### Fixed

- **Weibo visitor wall no longer masquerades as article text.** `weibo_http` used to return the Sina Visitor System page as if it were content; it now reports the wall and falls back to `weibo_detail` (browser) when configured.
- **Partial subtitle success is success.** A subtitle fetch that returns some tracks is no longer discarded as a failure.
- **BOSS Zhipin detail URL used the wrong id.** `joblist.json` exposes both `securityId` (long API credential) and `encryptJobId` (short id). Building `/job_detail/<securityId>.html` 302s back to the homepage; the URL now uses `encryptJobId`.
- **BOSS Zhipin homepage cards no longer impersonate a job page.** When a redirect lands off `/job_detail/`, wide selectors (`.salary`, `.company-name`) matched homepage job cards and returned a salary unrelated to the requested JD. The bridge now verifies it is still on `/job_detail/<id>.html` and otherwise reports `job_page_not_found` instead of emitting half-real fields.
- **`boss_search.sh` `norm` was undefined on the Node side** (it only existed inside `page.evaluate`).
- **LinkedIn probes shared one search.** The two LinkedIn channels now reuse a single cached search under a lock instead of hitting LinkedIn twice per `air doctor` run.

### Still broken (and why)

Two actions are deliberately **not registered** as channels, because registering a channel that can never deliver would make "all channels reach a conclusion" meaningless. Both depend on third-party anti-bot control, not on our HTTP code:

- **Instagram search** — `upstream_broken`. `explore/tags/<tag>/` returns `net::ERR_HTTP_RESPONSE_CODE_FAILURE` in a browser and a 615 KB JS shell with `ssr_disabled_reason: fail_ssr_disabled` over plain HTTP; `/web/search/topsearch/` and `/api/v1/web/search/topsearch/` both return **HTTP 404** (the search endpoint is gone / private endpoints are closed to guests).
- **Facebook post search** — `upstream_broken`. The search page returns a login wall to guests; only the public page and the public people/page directory are readable, and those are what `search_facebook` actually covers.

Everything else has a conclusion. The only capability still missing (not broken — just not wired) is **Xiaoyuzhou pagination**.

### Needs credentials (3 channels)

- `transcribe_video / supadata_transcript` → `SUPADATA_API_KEY`
- `transcribe_video / groq_asr` → `GROQ_API_KEY`
- `check_x_credential / x_credential_probe` → X API credential via `air cred` (opt-in probe; on the verification machine the stored credential is rejected)

Configuration key for the first two: `[credentials]` in `~/.config/air/config.toml`. Nothing is required for text sources.

### Changed

- `README.md` / `README.zh-CN.md`: the platform section is now a measured 18-platform × action × status table instead of a prose list; login tables updated for BOSS Zhipin (calibrated detection) and LinkedIn / Facebook / Instagram (uncalibrated, conservative).
- `air/registry.yaml`: every channel carries an explicit `probe`; browser channels declare their bridge command env var.
- Version `0.1.0` → `0.2.0`.

### Notes for upgraders

- Browser channels need a bridge (built-in Playwright, or `AIR_BRIDGE_CMD` / `AIR_BRIDGE_BIN`). Without one they report `NEED_CONFIG` — that is a configuration gap, not a broken channel.
- Logins are stored per platform under `~/.air/browser-profiles/` and are **never** committed. Re-run `air login <platform>` if a login lapses; `air doctor` flips the channel back to `NEED_CREDENTIAL` when it does.
