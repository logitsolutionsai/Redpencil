# Redpencil

Checks and solves accounting, tax and finance work, and shows why each figure is right or wrong.

This package starts the Redpencil MCP server. The server is written in Python and runs through [uv](https://docs.astral.sh/uv/), which you need to install first. The first start downloads it from PyPI.

```json
{
  "mcpServers": {
    "redpencil": { "command": "npx", "args": ["-y", "redpencil"] }
  }
}
```

It can also answer from a terminal with your own key for Anthropic, OpenAI, Gemini, OpenRouter or Hugging Face:

```bash
npx -y redpencil ask "Is this working right?" --file working.pdf
```

If you have uv, `uvx redpencil` does the same without Node.js.

No accountant has reviewed the rules yet. Don't rely on them for real filings or advice.

The tools, examples and limits are in the [full README](https://github.com/logitsolutionsai/Redpencil#readme). Apache 2.0.
