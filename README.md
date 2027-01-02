<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.png" />
    <img src="docs/assets/logo.png" alt="A.I.R · Agent Intelligence Radar" width="560" />
  </picture>
</p>

<p align="center">
  <strong>Search a topic, distill a link or a book, and hand your AI evidence — not vibes.</strong>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT" /></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-3776AB.svg" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/tests-1855%20passed-brightgreen.svg" alt="Tests: 1855 passed" />
  <img src="https://img.shields.io/badge/version-0.5.0-informational.svg" alt="Version: 0.5.0" />
</p>

<p align="center">
  <strong>English</strong> | <a href="README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.png" />
    <img src="docs/assets/banner.png" alt="A.I.R Architecture Banner" width="100%" />
  </picture>
</p>

A.I.R (Agent Intelligence Radar) is a web-wide intelligence tool built for AI agents: search any topic across 26 platforms, or distill links, books, papers, and videos on demand. Drop it into your agent as a skill and it works out of the box with zero model setup — using your host agent's own model while the pipeline handles fetching, chunking, templates, and archiving. Every output ships with verifiable provenance so nothing gets made up along the way.

| You have | You say to your agent | You get |
|---|---|---|
| A **topic** ("agent memory systems") | "Search ＊＊＊ (a topic) for me" | A synthesis of what the whole result set says + a ranked list |
| A **link / book / paper / video** (for **humans** to read) | "Distill this for me" | A readable distillation |
| The same, when you want **an AI to reason over it** | "Distill this one for AI" | On-demand extra **insight distillation** (`<name>-洞察版.md`): structured index + atomic insights anchored to verbatim quotes, block/chapter locations, and stable IDs |

---

## Quick start

```bash
git clone https://github.com/wjl3285857571/Agent-Intelligence-Radar.git
cd Agent-Intelligence-Radar
python3 -m pip install -e .
```

Then run directly — **no model API key needed** in the default agent host mode:

```bash
# Search across platforms (pipeline collects & ranks; host model synthesizes)
air search "agent memory" --sources bilibili,weibo --top 8 --no-summary

# Prepare a link or book for distillation (pipeline fetches, chunks & stages templates; host model writes)
air distill ./book.epub --prepare --insights

# Topic research (decompose → first search → evidence-triggered supplement → deep reads + comments → citation checks → Chinese brief)
air research "most discussed AI coding workflow pain points on GitHub, X and Reddit in the last 7 days" --sources github,x,reddit --days 7 --depth deep --output-dir runs/air-research --json
air research "帮我找关于 Agent 自我进化的开源项目" --output-dir runs/projects --json
air research "怎么更好地写 Prompt？" --output-dir runs/methods --json
air research --env-probe --json
```

Outputs land in `runs/<run_id>/`: staged source/chunks, Markdown artifacts, and `manifest.json` (or `search.md` + `search.json` for search) with full provenance.

---

**Local history.** Runs in `runs/` link earlier distillations by source or topic. Set `--library ./archive --topic robotics` to search an existing AIR library. Identical complete inputs and matching settings reuse an existing edition. A bounded sentence comparison marks text changes. Earlier drafts stay local.

**Distillation profiles.** Use `air distill ./paper.pdf --profile tech --prepare` to stage a rubric for a host agent. Standalone runs check excerpts against the source and score each section. `distill` and `pipeline` accept `news`, `tech`, `finance`, `creator` or a trusted [Markdown rules file](everything_distill/templates/profile_tech.md). The five ranking weights and the section weights each total 100.

**Rolling reports.** `air pipeline --source all --sources google_news,hackernews --query robotics --days 30 --top 5` writes `report.md` and `manifest.json`. It checks UTC dates before deduplication and selection, separates undated leads and distinguishes index time from publication time. Add `--auto-pick` for full-text retrieval and `--distill` to archive the results.

**Keyless news and Telegram.** Use `air pipeline --source news --query robotics` for discovery. Han-script queries prefer Google News RSS, other queries prefer GDELT. A failed source falls back to its peer. Pin a provider with `gdelt` or `google_news`. Google redirect links remain headline leads. Use `air fetch https://t.me/s/telegram --limit 5` to read a public channel, or pass a public message URL to `air distill`.

Implicit all-source discovery skips the quota-limited Zhihu API. Explicitly selecting Zhihu allows one official request per discovery round. Its API probes check configuration only.

## Everyday use: just talk to your agent

Once A.I.R is installed as a skill, day-to-day use needs no commands at all — just say it in plain words:

- "Search ＊＊＊ (a topic) for me" → it runs the search and hands you the synthesis and the ranked list
- "Distill this for me: <link>" → it runs the distillation and first tells you what the piece says
- "Distill this paper for AI" → it additionally produces the insights edition

The command table below is a reference for standalone CLI mode and for developers who prefer calling it directly.

---

## Design principles

- **Host-first, zero model setup.** As an agent skill, A.I.R uses your host conversation's model by default — no duplicate API key required.
- **Honest failures.** 8 stable error classes (`NEED_CONFIG`, `NEED_CREDENTIAL`, `INPUT_ERROR`, `EMPTY_RESULT`, `TIMEOUT`, `UPSTREAM_BROKEN`, `PLATFORM_BLOCKED`, `RATE_LIMITED`); missing config never masquerades as missing login.
- **Search ≠ distillation.** Search synthesizes titles without pretending to have read full text; distillation processes one document at a time.
- **Provenance or it didn't happen.** Every archive carries 18 required fields (source, channel, model, timestamps, character counts, truncation flags) and fails loudly if one is missing.

---

## Commands (standalone CLI / developer reference)

| Command | What it does |
|---|---|
| `air search <query>` | Multi-platform discovery → dedupe → rank → synthesis (`--no-summary` hands the ranked list directly to the host agent). Writes `search.md` + `search.json`. |
| `air research <question>` | One-question multi-source research: decompose/route → first search round → evidence-triggered supplement → deep reads and comments → host proposes candidate claims → independent claim-level review (per-quote `direct_support` / `counterexample` / `background_only` / `insufficient_evidence`, plus what the quote proves and cannot prove) → binding validation and recomputable ranking → Chinese brief. Supports `--sources`, `--days`, `--depth quick\|standard\|deep`, `--output-dir`, `--json`; `--resume <run_dir> --synthesis <file>` writes the blind `claim_review_request.json` and enters `待复核`; `--resume <run_dir> --claim-review <claim_review.json>` validates and renders; `--validate <run_dir>` re-checks. Each claim states one explicit outcome; only `direct_support` for that same outcome votes, while a shared theme, cause, another consequence or a mere component fact is background and cannot accumulate across sub-conclusions; splitting a composite claim changes `claim_hash` and invalidates old reviews. Changing a claim, quote or source invalidates the old review; missing, stale or unlocatable reviews never vote or show full pass; conflicting valid reviews or claim assessments never vote and mark the claim `待复核` regardless of record order, while identical duplicate records count once; comment quotes are checked independently against the fixed UTC window (inclusive boundaries; missing or out-of-window timestamps never vote); a single evidence thread becomes a clue, same-platform threads are marked single-platform, and no valid main ranking yields `证据不足`. `report.md` opens with a one-screen summary (`## 一屏摘要`: sample window and per-platform in-window deep-read counts, limitations, ranked findings with discussion counts, platforms and up to two source links each, clue/pending counts and acceptance status) built from the same validation result as `ranking.json`, with detailed evidence after it; pending or insufficient results never show a stale ranking there. Writes `report.md`, `evidence.json`, `rounds/`, `coverage.json`, `budget.json`, `synthesis.json`, `claim_review_request.json`, `claim_review.json`, `ranking.json`, `verification.json`. |
| `air research <project/method question>` | Same command for project and method discovery (host mode, no new model service). `--plan-only` exposes explicit vs inferred intent, scene, dimensions, required sources and evidence standard; `--background`, `--search-terms`, `--language`, `--exclude`, `--replan <run_dir>` revise context with a trail. `--background` is local understanding only: it is never tokenized, translated, parsed for markers, or sent in any first-round, supplement, alias, relaxed, resumed or replanned request. Public words must be passed separately with `--search-terms "term1, term2"` (repeatable, at most 8 short terms); old `--background "检索词：a,b"` usage migrates to `--background "local note" --search-terms "a,b"`, and legacy marker prose is never promoted automatically. Chinese or English themes are kept in real GitHub/social queries (no generic "open source project" probe); missing terms produce `insufficient_query_terms`; hard constraints are checked against README/tree/releases; named repo links are looked up directly. Composite requirements (a known object plus action/limit wording, e.g. batch background removal rather than just photos) keep public action phrases whole (no glued synonym pairs such as `"photos images"` or `"offline local"`); retrieval pre-screening may use same-sentence word cues, but the host makes the semantic judgment per requirement and writes `conditions: [{requirement, evidence_id, quote, decision, rationale}]`. `decision` is `supports` / `contradicts` / `needs_verification`; a sentence that batches photo resizing while limiting background removal to one photo at a time is judged `contradicts` or `needs_verification`. The program checks verbatim quotes, repo ownership, substantive source kind, current (non-roadmap) text, per-requirement completeness and decision binding; it no longer treats word co-occurrence as semantic confirmation. Missing decisions or non-`supports` judgments drop the candidate to `needs_verification`. Every evidence and condition quote is also bound to the collector's `meta.repo` and the normalized target repo: missing or cross-repo attribution is reported as `ownership_issues`, cross-repo quotes only appear as `cross_repo_clues` and never back the target repo, and any ownership problem prevents `完整通过`. Discovery follows search, owner repos, README links, substantive forks and social aliases back to repos, dedupes reposts/cycles and never runs foreign code. Host reads `synthesis_request.json` (long bodies chunked under `chunks/` + `digest.json`, expand on demand with `--expand <run_dir> --evidence <id>`) and writes `synthesis.json` (`air.research.discovery_synthesis.v1`); validation binds verbatim quotes, marks authored examples, ranks, and writes `report.md` (including per-requirement evidence) + `answer.md`. `--history <prev_run>` reuses unchanged README/tree/release material only after confirming same project type/time/materials, re-evaluates changed/archived repos, preserves context for removals/behavior/dependency changes, and labels insufficient baselines; "重新全面调研" (`fresh_full`) ignores old candidates as scope. `--env-probe` is an offline local probe of dependencies, optional bridge and search/body/comments/subtitles capabilities (`missing_dependency`, `NEED_CONFIG`, login, 403, 429, empty result); one 403 never implies a datacenter-IP ban. Real Muse VM remains unverified when unavailable. `--answer <run_dir>` prints the validated chat reply; `--usage <run_dir>` reports observable chars/requests (model tokens not observable on host). |
| `air distill <url\|file>` | Fetch/ingest → distill → archive. Use `--prepare` in host mode (zero model config); omit `--prepare` for standalone CLI mode. Add `--insights` only when you want an additional AI-facing evidence distillation pass. |
| `air login <platform>` | One-time browser setup: give A.I.R its own profile, or take over a browser you already logged into. |
| `air doctor` | Channel health, credential status, circuit-breaker state (`air cred` keychain commands are macOS-only; browser bridge works cross-platform). |
| `air discover <platform>` | Discovery only (no fetch, no distillation). |
| `air fetch <url>` | Fetch a single page's text. |
| `air pipeline` | Legacy pipeline entry, kept for compatibility. |

---

## Channels

65 registered channels across 28 platforms, all measured (other platforms on 2026-12-04, Kuaishou and Tieba on 2026-12-06): **57 `ok`, 6 `needs_credential`, 2 `rate_limited` (Semantic Scholar anonymous pool, stage F.4), 0 `no_probe`, 0 `upstream_broken`**. The 57 `ok` rows include the 33 browser channels measured with the bridge environment from `docs/channel-status.md` §E.7 / §G / §H / §I / §J / §L; in a bare shell those report `NEED_CONFIG`. Every claim below maps to a row in [`docs/channel-status.md`](docs/channel-status.md) (stages E, F, G, H, I, J and L, with the command and output summary for each).

| Platform | Actions | Status | Login |
|---|---|---|---|
| X | `fetch_x_post` (5 channels), `search_x_timeline`, `search_x_topic`, `search_x_keyword_cookie` | `ok` (the cookie channel itself: `needs_credential` — the stored X cookie is rejected upstream, see below) | Single posts: none (public syndication). Timeline / topic search: login (browser session). Keyword search over a cookie: `air cred` X record, currently expired |
| YouTube | `search_youtube` (2), `fetch_subtitle`, `transcribe_video` | `ok` | None |
| Bilibili | `search_bilibili`, `fetch_bilibili_comments`, `fetch_bilibili_creator` | `ok` (comments: 5950 total / 3 visible roots + 40 replies via the public reply API; creator: 40 of 468 videos through the space-page bridge, 2026-12-06) | Search / comments: none (public API + visitor SPI). Creator: none (guest space page); the space API is risk-controlled per IP (HTTP 412 / `code -352`), so a blocked run reports `PLATFORM_BLOCKED` instead of an empty list |
| RedNote (Xiaohongshu) | `search_xhs`, `fetch_xhs_comments`, `fetch_xhs_creator` | `ok` (comments: 470 total / 10 visible roots + 18 replies; creator: 118 notes, 2026-12-06) | **Login for all three** — search, note comments and profile pages only answer a logged-in browser. The bridges read the page's own `/api/sns/web/v2/comment/page` + `/comment/sub/page` and `/api/sns/web/v1/user_posted` responses (no replay, no signing, no cookie access); when the first comment page only covers part of the thread, `comment_count` (the note's own count) and `visible_comment_count` are both reported with `login_limited=true`. An expired session raises `NEED_CREDENTIAL` instead of returning an empty list |
| TikTok CN (Douyin) | `search_douyin` (2), `fetch_douyin_detail` (2), `fetch_douyin_comments`, `fetch_douyin_creator` | `ok` (fetch: guest share page, video **and** image albums — caption into `text`, image URLs into `media.images`; comments: 991 total / 5 visible roots; creator: 57 of 117 posts, 2026-12-06) | Search: login. Fetch: **none** (anonymous guest cookie only); browser bridge is the fallback. Comments / creator: none for the guest browser (page-signed requests read back from the page itself); the sub-reply panel only opens on a real user gesture, so `sub_comment_total` vs `sub_comment_count` is reported instead of claiming there are no replies |
| Weibo | `search_weibo`, `fetch_weibo`, `fetch_weibo_comments`, `fetch_weibo_creator` (4) | `ok` | None (mobile guest; comments 1527 total/20 visible + creator 11 posts, 2026-12-06) |
| Zhihu | `search_zhihu`, `fetch_zhihu`, `fetch_zhihu_comments`, `fetch_zhihu_creator` | `ok` (comments 131 total / 10 visible + 1 reply; creator 40 of 271 answers, 2026-12-06) | Search: login (guest plain HTTP gets HTTP 400 unsigned API / HTTP 403 anti-crawl shell, 2026-12-06). Question pages: guest. **Comments and people pages: login** — the comment panel and `/people/<token>/answers` only answer an account-holding browser; the bridge reports `NEED_CREDENTIAL` instead of an empty list |
| Xueqiu | `search_xueqiu` | `ok` | Login |
| Reddit | `search_reddit`, `fetch_reddit_post`, `fetch_reddit_comments` | `ok` (guest: search 5/5 rows; post 662-char body + 1 image + score / comment count; 100 visible comments = 53 roots + 47 replies out of `comment_count=195`) | None for the guest browser route. Plain HTTP on `reddit.com/*.json` returns **HTTP 403** (Reddit shut down anonymous `.json` / public RSS access by policy; `r.jina.ai` blocked too), so the JSON channel is opt-in via `AIR_REDDIT_PROXY` (see below); without it the chain falls through to the guest browser bridge, which reads the rendered `shreddit-post` / `shreddit-comment` DOM. Guests see a subset of a busy thread (`login_limited=true` with `visible_comment_count` vs `comment_count`), reported instead of pretending there are no more replies |
| GitHub | `search_github` | `ok` | None (anonymous quota) |
| V2EX | `fetch_v2ex` (2), `fetch_v2ex_node` (2) | `ok` (node browse: node info + 10 topics for `python` from the official public API) | None |
| Xiaoyuzhou | `fetch_podcast` | `ok` (no pagination) | None |
| RSS | `fetch_feed` | `ok` | None |
| open web | `read_web` | `ok` | None |
| LinkedIn | `search_linkedin`, `fetch_linkedin_job` | `ok` | None (anonymous public layer) |
| Facebook | `search_facebook` (public directory), `fetch_facebook_page` | `ok` | Public layer only. Post search: `upstream_broken` (login wall, deliberately not registered) |
| Instagram | `fetch_instagram_page` | `ok` | Public posts / profiles only. Search: `upstream_broken` (guest endpoints 404, deliberately not registered) |
| BOSS Zhipin | `search_boss`, `fetch_boss_job` | `ok` after `air login boss` | **Login required** (guests get 302 to `/web/user/`); reports `NEED_CREDENTIAL` until you log in |
| Hacker News | `search_hackernews` (Algolia), `fetch_hn_item` (Firebase) | `ok` | None (public APIs) |
| arXiv | `search_arxiv`, `fetch_arxiv_paper` | `ok` (abstract + metadata only) | None (public Atom API) |
| Semantic Scholar | `search_semantic_scholar`, `fetch_semantic_scholar_paper` | `rate_limited` for search (anonymous pool 429); read verified once | None; optional `SEMANTIC_SCHOLAR_API_KEY` for higher quota |
| Bluesky | `search_bluesky`, `fetch_bluesky_post` | `ok` | None (public AppView XRPC) |
| Douban | `search_douban`, `fetch_douban_subject` (movie / book / music subject pages) | `ok` | None (guest browser; the subject pages' JS challenge is solved by the site's own script) |
| Liepin | `search_liepin`, `fetch_liepin_job` | search `ok`; job detail `needs_credential` (guest quota exhausted → 302 to the login landing page) | Search: none. Reading JDs: `air login liepin` recommended |
| Xianyu (Goofish) | `search_xianyu`, `fetch_xianyu_item` | `ok` (logged in; search cards carry raw price / wanted count / seller block, item pages give title / price / description / seller labels) | **Login required** (guest search page renders nothing, item page shows a network error) → `air login xianyu` |
| Maimai | `search_maimai` (gossip search), `fetch_maimai_post` (single gossip post) | `ok` (logged in; search cards carry anonymized author / preview / likes / comments, post pages give author / time / circle / topics / body) | **Login required** (guests get 302 to `/platform/login`) → `air login maimai` |
| Kuaishou | `search_kuaishou`, `search_kuaishou_hot`, `fetch_kuaishou_detail`, `fetch_kuaishou_comments`, `fetch_kuaishou_creator` | hot list / detail / root comments `ok`; keyword search and creator works list `needs_credential` | Guest-reachable: the 精选/热榜 page (`/brilliant`), video detail pages and root comments. **Login required** for keyword search and a creator's works list (a guest page issues no request) → `air login kuaishou`; sub-comments are not loaded for guests, reported as `sub_comments_available=false` |
| Tieba (Baidu) | `search_tieba`, `fetch_tieba_post`, `fetch_tieba_comments` | `ok` (guest: search 5/5 rows with title / author / reply count; post 125-char body + 2 images; 13 root floors + 19 sub-floors) | None for search (mobile guest JSON `/mo/q/search/thread`). Post pages are HTTP 403 `百度安全验证` over plain HTTP, so detail / comments read the page's own `/c/f/pb/page_pc` in a guest browser; a busy thread is partly collapsed for guests (`login_limited=true` with `comment_count` vs `visible_post_num`), reported instead of pretending the thread has that many replies |

Four channels are `needs_credential`: three are missing a config key (listed below), the fourth is the Liepin job-detail login wall in the table above.

**Reddit JSON route (`AIR_REDDIT_PROXY`, optional).** Reddit answers `.json` with HTTP 403 from IPs it blocks, so `reddit_post_json` / `reddit_comments_json` only run when you point them at an egress that Reddit accepts:

```bash
export AIR_REDDIT_PROXY="http://127.0.0.1:7890"     # forward proxy (URL still targets reddit)
export AIR_REDDIT_PROXY="https://relay.example/"    # reader/relay prefix (trailing slash)
```

With it set, the JSON channel runs first and the guest browser bridge stays as the fallback; `air doctor --action fetch_reddit_post` performs one real `.json` read. Unset, those channels report `NEED_CONFIG` (a missing config, not a missing login) and the browser route serves the request. The JSON route itself is **not verified against a live proxy on the author's machine** — see `docs/channel-status.md` §M.5.

**`--sources all` scope.** `air search --sources all` runs every *discovery* entry of the platform registry (`_DISCOVERY_REGISTRY` in `air/pipeline.py`). **Tieba** (`search_tieba`, guest mobile JSON — no login, no cookie) and **Reddit** (`search_reddit`, guest/login browser bridge; `NEED_CONFIG` without a bridge, `NEED_CREDENTIAL` when the bridge reports a login wall) are now part of that round, appended after the platforms that were already there so they never win a canonical-URL collision. Two things deliberately stay out: the **two-piece actions** (`fetch_*_comments` / `fetch_*_creator`) are fetch, not discovery, so they are not in `all`; and **Kuaishou keyword search** waits until its login state is verified (a `# TODO` in the registry marks the spot). See `docs/channel-status.md` §R.

- `transcribe_video / supadata_transcript` → `SUPADATA_API_KEY` ([supadata.ai](https://supadata.ai))
- `transcribe_video / groq_asr` → `GROQ_API_KEY` ([console.groq.com/keys](https://console.groq.com/keys))
- `check_x_credential / x_credential_probe` → an X API credential via `air cred` (opt-in probe; on this machine the stored one is rejected, reported as `NEED_CREDENTIAL`)
- `search_x_keyword_cookie / x_graphql_search` → the same `air cred` X record, used as a real session cookie: the channel serializes the whole stored cookie set into one `Cookie` header and GETs `https://x.com/i/api/graphql/<queryId>/SearchTimeline` directly (no browser, no page interception, no login). The operation id rotates upstream and is never hardcoded — pass it via `AIR_X_QUERY_IDS='{"SearchTimeline":"<id>"}'` (the browser topic channel resolves the current one from the page it opens). With the record on this machine the upstream answers **HTTP 403**, so the channel reports `NEED_CREDENTIAL` (`credential_rejected`) instead of an empty result; re-run `air cred` after logging in again to revive it. See `docs/channel-status.md` §Q

Nothing here is faked: a channel that cannot deliver reports `NEED_CREDENTIAL`, `PLATFORM_BLOCKED` or `UPSTREAM_BROKEN` with the upstream response attached — never an empty result pretending to be a search. Xiaoyuzhou pagination is the one capability not wired up yet; contributions welcome (email at the end of this README, or open a PR).

## Two separate distillation modes

- **Standard distillation (`air distill`)** is written for **human reading**: it turns a link, paper, book, or video into a clean, readable Markdown summary.
- **Insight distillation (`air distill --insights`)** is a **separate, on-demand pass for AI consumption**. It is only triggered when you explicitly pass `--insights` (for example, when handing a long paper or book to an AI assistant to analyze, cross-check, or debate). It produces an additional `<name>-洞察版.md` containing a structural table plus atomic insights—each anchored to its **type**, **source location (block/chapter)**, **verbatim quote**, and **ID**—so the AI reasons over verifiable source evidence instead of improvising.

---

## What it can distill, and what you get

**Inputs** — links or files:

- **Platform content**: links from TikTok CN (Douyin), RedNote (Xiaohongshu), Bilibili, YouTube, Weibo, Zhihu, Xueqiu, Xiaoyuzhou, Reddit, Hacker News, Baidu Tieba, Bluesky and V2EX, plus X threads and long-form posts
- **Web articles**: ordinary web pages and RSS articles
- **Books, papers & documents**: EPUB, PDF, DOCX, TXT and Markdown, local files or online links (including arXiv paper pages — papers get a dedicated processing route)
- **Video & audio**: subtitles are used when available; otherwise the media is transcribed first, then distilled

**Outputs**:

- A **distillation** in Markdown: first a coherent retelling — what it is, its core claim, how it unfolds, and the points most worth remembering — then the distilled structure and key points. Grounded strictly in the source; nothing the source does not say is added or guessed.
- On demand, an **insights edition**: a structure table plus atomic insights, each anchored to its type, source location, a verbatim quote and an ID.
- An **archive record**, `manifest.json`: 18 fields — source, channel, the model actually used, timestamps, character counts, truncation flags — stored with the artifacts under `runs/`, ready to be checked at any time.

---

## Browser & login

A.I.R is browser-agnostic: it speaks a tiny stdin-JS / stdout-JSON bridge protocol and never reads cookie files by default.

Platforms that need login split into two groups, handled automatically by `air login <platform>`:

| Platforms | How login works | Detection |
|---|---|---|
| **X / RedNote (Xiaohongshu) / Douyin / BOSS Zhipin** | Auto-detect: checks whether you're already logged in and returns immediately if so; otherwise opens a headed browser, you log in yourself, and the window re-checks every 2 s and saves the profile once it detects the login | Logged-in-only elements (account switcher / compose button, "Publish" + profile link, `user/self` + message entry, BOSS top nav + avatar) |
| **LinkedIn / Facebook / Instagram** | Auto-detect, criteria not yet calibrated against a real logged-in session: it only ever reports "logged in" on a positive signal, so an unrecognised page counts as "not logged in" (conservative — never a false positive) | Logged-in-only elements; unverified |
| **Zhihu / Xueqiu / Reddit / Weibo / Bilibili / GitHub** | Confirm-only: just opens the login page; you log in and close the window yourself — it does **not** auto-detect the login state | None |

- **How to log in**: `air login <platform>`. Each platform gets its own profile (`~/.air/browser-profiles/<platform>`) so they never overwrite each other and are reused across runs. X / Xiaohongshu / Douyin / BOSS Zhipin have calibrated auto-detection, LinkedIn / Facebook / Instagram have uncalibrated ones; the other six are "open the page and confirm yourself".
- **What happens if you can't log in**: with no bridge configured (Playwright not installed, `AIR_BRIDGE_CMD` / `AIR_BRIDGE_BIN` not set) you get `NEED_CONFIG` with a copy-paste install command; with a bridge but no login, searches report `NEED_CREDENTIAL` with the login URL — **never a fake empty result**.
- **Non-interactive environments** (CI / no desktop): `air login` does not hang — it reports `INPUT_ERROR` and lists the `--mode playwright|cdp|import` flags.
- **How to discover an expired login**: X / Xiaohongshu / Douyin / BOSS Zhipin have an active probe — `air doctor` re-checks login state (24 h cache) and flips the channel from `ok` to `NEED_CREDENTIAL` when it lapses; Zhihu / Xueqiu / Reddit have no active probe, so expiry surfaces only as `NEED_CREDENTIAL` at search time. The login-state cache is valid for 24 hours and re-checks after that.

Protocol details and custom adapters live in [`examples/browser_bridge/README.md`](examples/browser_bridge/README.md); the full 18-platform login matrix (login required × detection × expiry handling) lives in [`docs/channel-status.md`](docs/channel-status.md).

---

## Credentials & Standalone CLI

### 1. Video/Audio ingestion credentials (single unified entry)

**Supadata** (video subtitles/transcripts) and **Groq** (audio/video transcription) are core ingestion services on the main distillation pipeline — not optional plugins. Fill them once in `~/.config/air/config.toml` (copy from `examples/config.toml.example`) when installing the skill:

```toml
[credentials]
supadata_api_key = "sd_..."    # https://supadata.ai
groq_api_key = "gsk_..."       # https://console.groq.com/keys
```

Missing keys fail with `NEED_CREDENTIAL` pointing only to `~/.config/air/config.toml` (`$AIR_CONFIG` overrides the path). Text web pages and local documents require no keys at all.

**How to get the two keys**: both services use email sign-up with a free tier. Register at [Supadata](https://supadata.ai) and [Groq](https://console.groq.com/keys), create an API key in each console, then simply hand the keys to your agent — it writes them into the single credentials entry above for you, once, and never asks again.

### 2. Standalone CLI mode (outside an AI agent)

When running `air distill <target>` (without `--prepare`) directly in a terminal outside any AI agent host, A.I.R calls an external OpenAI-compatible endpoint. In standalone CLI mode only, configure `AIR_DISTILL_MODEL` + `OPENAI_API_KEY` (and optional `AIR_DISTILL_BASE_URL`), or set `[distill]` in `~/.config/air/config.toml`; if unconfigured, standalone CLI mode fails loudly with `NEED_CONFIG`.

---

## Optional Lightweight JS-Rendering Tier

- **Lightpanda (AGPL-3.0)** — optional lightweight headless JS-rendering engine (`read_web` → `lightpanda_fetch`, between `generic_http` and a full browser; external binary only, never bundled). Triggered only when HTTP text is too short or an obvious JS shell; validates `200 <= http_status < 400` and meaningful text gain, falls back from `--strip-mode clutter` to full dump once before giving up, and skips sites in the configurable skip list (default `juejin.cn`, `sspai.com`, `bilibili.com`; extend via `AIR_LIGHTPANDA_SKIP_HOSTS`). Configured via `PATH` or `AIR_LIGHTPANDA_BIN`; when absent, `read_web` stays on HTTP and `air doctor` reports `NEED_CONFIG`.

*(Guest X index search `x_public_search` and paginated X comments `x_public_comments` are built natively into A.I.R in pure Python with zero external CLI dependencies.)*

## Related

`everything_distill/` is the built-in document ingestion and distillation engine that powers `air distill` and `air search` synthesis, and can also be used standalone as a deep-reading CLI (`python3 -m everything_distill`). Local PDF/EPUB/DOCX parsing uses `everything_distill.ingest` (some formats rely on standard system tools such as `pdftotext` when available).

## License

MIT — see [LICENSE](LICENSE). © 2026 LeoooWan

## Feedback & security reports

Suggestions, bug reports and ideas are welcome by email: **wjl3285857571@gmail.com**. Please report security issues by email as well, instead of opening a public issue. And if you'd like to help wire up one of the not-yet-supported platforms (Xiaoyuzhou pagination), you are very welcome to join in and bring it online.
