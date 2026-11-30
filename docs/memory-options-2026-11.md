# Memory for Claude Code: plugins, benchmarks, what to use (2026-11-30)

Research done for this setup. Stars and last push: `gh api` on 2026-11-30. Marks: ✅ checked against the primary source, ⚠️ vendor-reported or secondary only.

## TL;DR
Two layers with different jobs, no third, no self-built store:
- **Markdown files** (CLAUDE.md, built-in auto memory, `.claude/rules/`) are the source of truth: rules, owner decisions, feedback, incidents. Small, curated, always or path-loaded, readable and editable by a person.
- **One searchable journal** (here: claude-mem) answers "how did we do this two weeks ago" and keeps work state across sessions. Search on demand; inject little.
- Graph or vector memory systems did not beat simple file search at an equal context budget, and cost more. A code graph is a different tool (navigation, not memory) and is worth an A/B only on large repos.

## Plugins and MCP servers (session/fact memory)
| Name | Writes | Storage | ⭐ / last push | Best for |
|---|---|---|---|---|
| claude-mem | auto (hooks + small observer model) | local SQLite + Chroma | 120.7k / 11-30 | automatic journal of every session, search, work state |
| mem0 (+ Claude Code plugin) | auto + explicit | vector, cloud or self-host | 69.6k / 11-27 | user/agent facts, chat apps |
| official MCP memory server | explicit tool calls | JSONL knowledge graph | monorepo | tiny entity/relation notes; `read_graph` dumps everything |
| Basic Memory | explicit | Markdown + SQLite index | 4.8k / 11-29 | human-readable knowledge base (wikilinks) |
| Serena | explicit | Markdown in `.serena/` | 31.8k / 11-27 | really code navigation (LSP); memory is a side feature |
| Supermemory (claude-supermemory) | auto, 4 hooks | cloud | 2.8k / 11-25 | claude-mem-like without local infra; data in the cloud |
| mcp-memory-service | explicit + consolidation | self-host | 2.2k / 11-29 | shared memory for several agents |
| Beads | explicit CLI | Dolt | 29.2k / 11-30 | task memory (an issue graph for agents), not facts |
| claude-remember ("remember" in the official marketplace) | auto, model → daily md logs | Markdown | 216 / 11-29 | light "what did I do yesterday"; duplicates claude-mem if both run |
| Letta / claude-subconscious | agent-managed | Letta server | 25.6k / 2.9k | its own agent framework; the plugin is a demo |
| ByteRover/Cipher, mem0-mcp/OpenMemory | — | — | archived | avoid |

Anthropic ships no memory plugin; the built-in one is auto memory (below).

## Graph systems
Fact/knowledge graphs: Graphiti/Zep (temporal KG, facts with validity windows; Neo4j/FalkorDB, an LLM call per write; 33.2k), Cognee (33.7k), LightRAG (41.0k), Microsoft GraphRAG (36.8k), OpenViking (43.0k), MemOS (12.5k), HippoRAG (4.1k), A-Mem (1.2k, stale), Mem0's graph mode, small MCP graph servers (mcp-knowledge-graph, mcp-neo4j, memory-graph). Kuzu (embedded graph DB) is archived since 2025-10.
Code graphs (a map of symbols/calls, not session memory): graphify (155k), codegraph (79k, installs into Claude Code with one npx), codebase-memory-mcp (49k), GitNexus (49k), code-graph-rag (5.5k), CodeGraphContext (4.5k).

## What was actually measured
Chat memory (LoCoMo / LongMemEval):
- Mem0 paper (arXiv 2504.19413, vendor) ✅: LoCoMo J — Mem0 66.9, Mem0-graph 68.4, Zep 66.0, RAG 61.0, OpenAI memory 52.9, **full context 72.9 (best)**. Mem0's win is cost: ~1.8k vs 26k tokens per query.
- Zep's reply ✅: re-ran itself to 75.14; Mem0 answered with 58.44 for Zep. No neutral re-run.
- Letta, "Is a Filesystem All You Need?" ✅ (vendor): an agent with grep/open over plain files scored **74.0** on LoCoMo.
- LoCoMo audit (Penfield Labs + dial481/locomo-audit) ✅: 6.4 % of the answer key is wrong (ceiling ~93.6 %); the gpt-4o-mini judge accepts up to 63 % of deliberately wrong answers. Treat 90 %+ claims with suspicion.
- "Beyond Memory Leaderboards" (arXiv 2607.16848; authors also propose their own system) ✅: at an equal ~30K-char context budget, 0–10 judge — **simple RAG 7.25**, Mem0 6.97, Hindsight 6.53, **Cognee 5.28, Graphiti 5.27**. "The lead disappears" once the budget is controlled; Graphiti's original win came from raw episode text volume.

Coding agents:
- MemDev-Bench (arXiv 2610.27524; 3 of 11 authors from a memory vendor) ✅: 133 tasks *selected* because they fail without memory — no memory 35.3 %, raw past trajectories 39.1, Mem0 40.1, A-Mem 40.4, Supermemory 40.6, MemOS 36.8, **claude-mem 41.6** (42.6 with full repo history). On tasks that already pass: no difference. Memory also breaks some tasks that pass without it.
- "Evaluating AGENTS.md" (arXiv 2602.11988, ICLR 2026) ✅: repo context files bring no average gain in success and **+20 % cost**; human-written beat model-generated. Keep context files short and only for what the README does not say.
- Codebase-Memory (arXiv 2603.27277, by the tool's authors) ✅: answer quality 83 % vs 92 % for a file-reading agent, at **10× fewer tokens**.
- Anthropic memory tool + context editing ✅ (vendor): +39 % (memory + editing) / +29 % (editing only) on an internal agentic-search eval; −84 % tokens on a 100-turn web search. No model or N given.
- claude-mem "10–12× / 96 % savings" are the project's own numbers for code navigation, not memory ⚠️. No clean independent A/B of claude-mem on real work was found.

## Built-in memory in Claude Code (2.1.33x)
- CLAUDE.md hierarchy (managed / user / project / local, `@imports`, `.claude/rules/` with `paths:`); Anthropic: "target under 200 lines per CLAUDE.md". Nested CLAUDE.md files load when Claude reads files in that folder.
- Auto memory (since 2.1.59): the model writes `~/.claude/projects/<project>/memory/*.md` + a `MEMORY.md` index. The first **200 lines or 25 KB** of the index load at session start; topic files on demand. Keyed by the folder the session starts in, machine-local, not loaded into subagents. `autoMemoryDirectory` points it elsewhere — see [multi-repo-workspace.md](multi-repo-workspace.md) for using it to give ~50 repos one memory.
- Chat memory in the Claude apps does not reach Claude Code. The API memory tool (`memory_20250818`) is for people building their own agents.

## Sources
[MemDev-Bench](https://arxiv.org/abs/2610.27524) · [Evaluating AGENTS.md](https://arxiv.org/abs/2602.11988) · [Beyond Memory Leaderboards](https://arxiv.org/abs/2607.16848) · [Codebase-Memory](https://arxiv.org/abs/2603.27277) · [Mem0 paper](https://arxiv.org/abs/2504.19413) · [Letta filesystem benchmark](https://www.letta.com/blog/benchmarking-ai-agent-memory) · [Zep: Lies, Damn Lies & Statistics](https://blog.getzep.com/lies-damn-lies-statistics-is-mem0-really-sota-in-agent-memory/) · [LoCoMo audit](https://penfieldlabs.substack.com/p/we-audited-locomo-64-of-the-answer) · [locomo-audit](https://github.com/dial481/locomo-audit) · [Anthropic: context management](https://www.anthropic.com/news/context-management)
