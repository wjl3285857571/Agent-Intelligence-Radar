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
  <img src="https://img.shields.io/badge/tests-1004%20passed-brightgreen.svg" alt="Tests: 1004 passed" />
  <img src="https://img.shields.io/badge/version-0.1.0-informational.svg" alt="Version: 0.1.0" />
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

A.I.R (Agent Intelligence Radar) is a web-wide intelligence tool built for AI agents: search any topic across 14 platforms, or distill links, books, papers, and videos on demand. Drop it into your agent as a skill and it works out of the box with zero model setup — using your host agent's own model while the pipeline handles fetching, chunking, templates, and archiving. Every output ships with verifiable provenance so nothing gets made up along the way.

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
```

Outputs land in `runs/<run_id>/`: staged source/chunks, Markdown artifacts, and `manifest.json` (or `search.md` + `search.json` for search) with full provenance.

---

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
| `air distill <url\|file>` | Fetch/ingest → distill → archive. Use `--prepare` in host mode (zero model config); omit `--prepare` for standalone CLI mode. Add `--insights` only when you want an additional AI-facing evidence distillation pass. |
| `air login <platform>` | One-time browser setup: give A.I.R its own profile, or take over a browser you already logged into. |
| `air doctor` | Channel health, credential status, circuit-breaker state (`air cred` keychain commands are macOS-only; browser bridge works cross-platform). |
| `air discover <platform>` | Discovery only (no fetch, no distillation). |
| `air fetch <url>` | Fetch a single page's text. |
| `air pipeline` | Legacy pipeline entry, kept for compatibility. |

---

## Channels

34 registered channels across X, YouTube, Bilibili, TikTok CN (Douyin), RedNote (Xiaohongshu), Weibo, Zhihu, Xueqiu, Reddit, GitHub, V2EX, Xiaoyuzhou, RSS and the open web.

- **No login needed**: X threads & long-form (via public syndication), RSS, GitHub, V2EX, Bilibili search, Weibo guest API, Xiaoyuzhou public pages, generic web reading.
- **Login needed**: X timeline/topic search, TikTok CN (Douyin), RedNote (Xiaohongshu), Zhihu, Weibo detail, Zhihu/Xueqiu/Reddit search. These return `NEED_CREDENTIAL` when not logged in — never a fake empty result.
- **Not yet supported**: Xiaoyuzhou pagination, LinkedIn, BOSS Zhipin, Facebook, Instagram. These are simply not wired up yet — if you can bring one of them online, contributions are very welcome: email me (address at the end of this README) or open a PR.

The full matrix — including which channels need a browser, which need an API key, and what is not yet supported — lives in [`air/README.md`](air/README.md).

---

## Two separate distillation modes

- **Standard distillation (`air distill`)** is written for **human reading**: it turns a link, paper, book, or video into a clean, readable Markdown summary.
- **Insight distillation (`air distill --insights`)** is a **separate, on-demand pass for AI consumption**. It is only triggered when you explicitly pass `--insights` (for example, when handing a long paper or book to an AI assistant to analyze, cross-check, or debate). It produces an additional `<name>-洞察版.md` containing a structural table plus atomic insights—each anchored to its **type**, **source location (block/chapter)**, **verbatim quote**, and **ID**—so the AI reasons over verifiable source evidence instead of improvising.

---

## What it can distill, and what you get

**Inputs** — links or files:

- **Platform content**: links from TikTok CN (Douyin), RedNote (Xiaohongshu), Bilibili, YouTube, Weibo, Zhihu, Xueqiu and Xiaoyuzhou, plus X threads and long-form posts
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
Run `air login <platform>` to log in once with A.I.R's own profile (`~/.air/browser-profile`), or attach via CDP (`--remote-debugging-port=9222`) to a browser you already logged into.
Protocol details and custom adapters live in [`examples/browser_bridge/README.md`](examples/browser_bridge/README.md).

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

## Related

`everything_distill/` is the built-in document ingestion and distillation engine that powers `air distill` and `air search` synthesis, and can also be used standalone as a deep-reading CLI (`python3 -m everything_distill`). Local PDF/EPUB/DOCX parsing uses `everything_distill.ingest` (some formats rely on standard system tools such as `pdftotext` when available).

## License

MIT — see [LICENSE](LICENSE). © 2026 LeoooWan

## Feedback & security reports

Suggestions, bug reports and ideas are welcome by email: **wjl3285857571@gmail.com**. Please report security issues by email as well, instead of opening a public issue. And if you'd like to help wire up one of the not-yet-supported platforms (Xiaoyuzhou pagination, LinkedIn, BOSS Zhipin, Facebook, Instagram), you are very welcome to join in and bring it online.
