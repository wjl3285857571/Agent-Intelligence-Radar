# AIR · Agent Intelligence Radar

**Search a topic, distill a link or a book, and hand your AI evidence — not vibes.**

AIR is a command-line tool (and an agent skill) that does three things:

| You have | You run | You get |
|---|---|---|
| A **topic** ("agent memory systems") | `air search` | A synthesis of what the whole result set says + a ranked list |
| A **link / book / paper / video** (for **humans** to read) | `air distill` | A readable distillation |
| The same, when you want **an AI to reason over it** | `air distill --insights` | On-demand extra **insight distillation** (`<name>-洞察版.md`): structured index + atomic insights anchored to verbatim quotes, block/chapter locations, and stable IDs |

It is a plain Python program with no host dependency: any agent that can run a shell can use it, and humans can use it directly.

---

## Quick start

```bash
git clone https://github.com/wjl3285857571/air.git
cd air
python3 -m pip install -e .            # installs PyYAML and the `air` CLI
```

*(You can also run without installing the entry point via `python3 -m pip install PyYAML` and `python3 -m air ...`.)*

### 1. Configure a model (once)

AIR ships **no default model** — deliberately. Pick any OpenAI-compatible endpoint:

```bash
export AIR_DISTILL_MODEL=gpt-4o-mini            # any model id your provider exposes
export OPENAI_API_KEY=sk-...                    # your key, never committed
# export AIR_DISTILL_BASE_URL=https://api.your-provider.example/v1   # if not OpenAI
```

Or put it in a config file **outside the repo**:

```bash
mkdir -p ~/.config/air
cp examples/config.toml.example ~/.config/air/config.toml   # then edit [distill]
```

Resolution order: `AIR_DISTILL_MODEL` → `[distill].model` in `$AIR_CONFIG` (default `~/.config/air/config.toml`) → `NEED_CONFIG` with a message telling you exactly what to set.

### 2. Run something

```bash
# Search across platforms (no per-item distillation; one synthesis call)
python3 -m air search "agent memory" --sources bilibili,weibo --top 8

# Distill one link
python3 -m air distill "https://x.com/someone/status/123456"

# Distill a local book and also produce the AI-facing insight sheet
python3 -m air distill ./book.epub --insights
```

Outputs land in `runs/<run_id>/`: a Markdown file plus `manifest.json` with provenance.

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

## Browser & login

AIR does not require any specific browser. It speaks a tiny bridge protocol (JS in on stdin, one JSON line out), and ships two adapters:

1. **Own profile (default)** — `air login <platform>` opens a browser window, you log in once, the profile is reused from `~/.air/browser-profile`.
2. **Take over your browser (CDP)** — if you already run Chrome/Edge with `--remote-debugging-port=9222`, AIR attaches to it. No cookie files are read.

AIR never reads cookie files by default. See `examples/browser_bridge/README.md` for the protocol and how to plug in your own adapter.

---

## Design principles

- **No hidden defaults.** No built-in model, gateway, or machine-specific path. Unconfigured = a clear `NEED_CONFIG`, not a silent fallback.
- **Honest failures.** 8 stable error classes (`NEED_CONFIG`, `NEED_CREDENTIAL`, `INPUT_ERROR`, `EMPTY_RESULT`, `TIMEOUT`, `UPSTREAM_BROKEN`, `PLATFORM_BLOCKED`, `RATE_LIMITED`). "Not configured" never masquerades as "not logged in", and a circuit breaker never reports "0 errors".
- **Search ≠ distillation.** Search synthesizes across titles; it does not pretend to have read the articles. Distillation is for one document at a time.
- **Provenance or it didn't happen.** Every archive carries 18 required fields (source, channel, model, timestamps, character counts, truncation flags) and fails loudly if one is missing.

## Two separate distillation modes

- **Standard distillation (`air distill`)** is written for **human reading**: it turns a link, paper, book, or video into a clean, readable Markdown summary.
- **Insight distillation (`air distill --insights`)** is a **separate, on-demand pass for AI consumption**. It is only triggered when you explicitly pass `--insights` (for example, when handing a long paper or book to an AI assistant to analyze, cross-check, or debate). It produces an additional `<name>-洞察版.md` containing a structural table plus atomic insights—each anchored to its **type**, **source location (block/chapter)**, **verbatim quote**, and **ID**—so the AI reasons over verifiable source evidence instead of improvising.

## Related

`ed/` is the built-in document ingestion and distillation engine that powers `air distill` and `air search` synthesis, and can also be used standalone as a deep-reading CLI (`python3 -m ed`). Local PDF/EPUB/DOCX parsing uses `ed.ingest` (some formats rely on standard system tools such as `pdftotext` when available).

## License

MIT — see [LICENSE](LICENSE). © 2026 LeoooWan
