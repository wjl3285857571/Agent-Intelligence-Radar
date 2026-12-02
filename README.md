<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/logo-dark.png" />
    <img src="docs/assets/logo.png" alt="AIR · Agent Intelligence Radar" width="560" />
  </picture>
</p>

<p align="center">
  <strong>Search a topic, distill a link or a book, and hand your AI evidence — not vibes.</strong>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT" /></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-3776AB.svg" alt="Python 3.11+" />
  <img src="https://img.shields.io/badge/tests-1000%20passed-brightgreen.svg" alt="Tests: 1000 passed" />
  <img src="https://img.shields.io/badge/version-0.1.0-informational.svg" alt="Version: 0.1.0" />
</p>

<p align="center">
  <strong>English</strong> | <a href="README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.png" />
    <img src="docs/assets/banner.png" alt="AIR Architecture Banner" width="100%" />
  </picture>
</p>

Agent Intelligence Radar (AIR) turns the open web into evidence you can check. Give it a topic and it sweeps 34 channels across 14 platforms, then synthesizes what the results actually say. Give it a link, a book, a paper or a video and it distills the piece into a clean brief for humans — or, on request, an evidence-grade edition for an AI, where every insight is pinned to a verbatim quote and its place in the source. Every run is archived with full provenance: source, channel, model and truncation flags included.

| You have | You run | You get |
|---|---|---|
| A **topic** ("agent memory systems") | `air search` | A synthesis of what the whole result set says + a ranked list |
| A **link / book / paper / video** (for **humans** to read) | `air distill` | A readable distillation |
| The same, when you want **an AI to reason over it** | `air distill --insights` | On-demand extra **insight distillation** (`<name>-洞察版.md`): structured index + atomic insights anchored to verbatim quotes, block/chapter locations, and stable IDs |

---

## Quick start

```bash
git clone https://github.com/wjl3285857571/agent-intelligence-radar.git
cd agent-intelligence-radar
python3 -m pip install -e .            # installs PyYAML and the `air` CLI
```

Configure any OpenAI-compatible endpoint (AIR ships no default model — unconfigured runs fail loudly with `NEED_CONFIG`):

```bash
export AIR_DISTILL_MODEL=gpt-4o-mini            # any model id your provider exposes
export OPENAI_API_KEY=sk-...                    # your key, never committed
# export AIR_DISTILL_BASE_URL=https://api.your-provider.example/v1   # if not OpenAI
```

Or copy `examples/config.toml.example` to `~/.config/air/config.toml` (outside the repo) and edit `[distill]` (`AIR_DISTILL_MODEL` overrides `$AIR_CONFIG`).

```bash
# Search across platforms (no per-item distillation; one synthesis call)
air search "agent memory" --sources bilibili,weibo --top 8

# Distill one link or local book (add --insights for the AI-facing edition)
air distill ./book.epub --insights
```

Outputs land in `runs/<run_id>/`: a Markdown artifact plus `manifest.json` (or `search.md` + `search.json` for search) with full provenance.

---

## Design principles

- **No hidden defaults.** No built-in model, gateway, or machine-specific path; missing config fails with `NEED_CONFIG`.
- **Honest failures.** 8 stable error classes (`NEED_CONFIG`, `NEED_CREDENTIAL`, `INPUT_ERROR`, `EMPTY_RESULT`, `TIMEOUT`, `UPSTREAM_BROKEN`, `PLATFORM_BLOCKED`, `RATE_LIMITED`); missing config never masquerades as missing login.
- **Search ≠ distillation.** Search synthesizes titles without pretending to have read full text; distillation processes one document at a time.
- **Provenance or it didn't happen.** Every archive carries 18 required fields (source, channel, model, timestamps, character counts, truncation flags) and fails loudly if one is missing.

---

## Commands

| Command | What it does |
|---|---|
| `air search <query>` | Multi-platform discovery → dedupe → rank → **one** synthesis call over the result set. Writes `search.md` + `search.json`. |
| `air distill <url\|file>` | Fetch/ingest → human-readable distillation → archive. Add `--insights` only when you want an additional AI-facing evidence distillation pass. |
| `air login <platform>` | One-time browser setup: give AIR its own profile, or take over a browser you already logged into. |
| `air doctor` | Channel health, credential status, circuit-breaker state (`air cred` keychain commands are macOS-only; browser bridge works cross-platform). |
| `air discover <platform>` | Discovery only (no fetch, no distillation). |
| `air fetch <url>` | Fetch a single page's text. |
| `air pipeline` | Legacy pipeline entry, kept for compatibility. |

---

## Channels

34 registered channels across X, YouTube, Bilibili, Douyin, Xiaohongshu, Weibo, Zhihu, Xueqiu, Reddit, GitHub, V2EX, Xiaoyuzhou, RSS and the open web.

- **No login needed**: X threads & long-form (via public syndication), RSS, GitHub, V2EX, Bilibili search, Weibo guest API, Xiaoyuzhou public pages, generic web reading.
- **Login needed**: X timeline/topic search, Douyin, Xiaohongshu, Zhihu, Weibo detail, Zhihu/Xueqiu/Reddit search. These return `NEED_CREDENTIAL` when not logged in — never a fake empty result.
- **Not implemented** (documented honestly rather than faked): Xiaoyuzhou pagination, LinkedIn, BOSS Zhipin, Facebook, Instagram.

The full matrix — including which channels need a browser, which need an API key, and what is deliberately unsupported — lives in [`air/README.md`](air/README.md).

---

## Two separate distillation modes

- **Standard distillation (`air distill`)** is written for **human reading**: it turns a link, paper, book, or video into a clean, readable Markdown summary.
- **Insight distillation (`air distill --insights`)** is a **separate, on-demand pass for AI consumption**. It is only triggered when you explicitly pass `--insights` (for example, when handing a long paper or book to an AI assistant to analyze, cross-check, or debate). It produces an additional `<name>-洞察版.md` containing a structural table plus atomic insights—each anchored to its **type**, **source location (block/chapter)**, **verbatim quote**, and **ID**—so the AI reasons over verifiable source evidence instead of improvising.

---

## Browser & login

AIR is browser-agnostic: it speaks a tiny stdin-JS / stdout-JSON bridge protocol and never reads cookie files by default.
Run `air login <platform>` to log in once with AIR's own profile (`~/.air/browser-profile`), or attach via CDP (`--remote-debugging-port=9222`) to a browser you already logged into.
Protocol details and custom adapters live in [`examples/browser_bridge/README.md`](examples/browser_bridge/README.md).

---

## Related

`ed/` is the built-in document ingestion and distillation engine that powers `air distill` and `air search` synthesis, and can also be used standalone as a deep-reading CLI (`python3 -m ed`). Local PDF/EPUB/DOCX parsing uses `ed.ingest` (some formats rely on standard system tools such as `pdftotext` when available).

## License

MIT — see [LICENSE](LICENSE). © 2026 LeoooWan
