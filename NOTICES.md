# Notices and credits

Crossvet began as a fork of [Open Deep Research](https://github.com/langchain-ai/open_deep_research) (MIT, © 2025 LangChain). This repository does not carry that commit history: it starts at the rebuilt 1.0.0, as one commit. Crossvet is the one-chat tool only, and no code from the fork remains in it. The original copyright notice is kept in [`LICENSE`](LICENSE).

Libraries Crossvet uses at run time, unchanged: [httpx](https://github.com/encode/httpx) (BSD-3-Clause), the [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) (MIT) and [python-dotenv](https://github.com/theskumar/python-dotenv) (BSD-3-Clause).

Optional, and off unless you turn it on: [BlockRun's router-core](https://github.com/BlockRunAI/router-core) (MIT), as the opt-in ranker. Crossvet does not bundle it. You clone it at the pinned commit, from the fork [j-zulick/router-core](https://github.com/j-zulick/router-core) or from upstream, `c3be611388780775471fee19bb1352602d478ef8`, and Crossvet checks its build before each use ([docs/BLOCKRUN.md](docs/BLOCKRUN.md)).

Works with, not bundled: [T3 Code](https://github.com/pingdotgg/t3code) by Ping (MIT). The official T3 Code desktop app starts `crossvet mcp` as an MCP server from its settings ([integrations/t3](integrations/t3/README.md)); Crossvet contains none of its code. The fork [j-zulick/t3code](https://github.com/j-zulick/t3code) is unofficial; its `crossvet-mcp-example` branch adds one test showing that T3 passes an MCP server's stdio arguments through, a docs example of that entry and a note that the fork is unofficial.
