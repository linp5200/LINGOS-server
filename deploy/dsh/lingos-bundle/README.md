# @lingos/dsh-bundle

Bundles LING OS's MCP tools into a DSH profile as a first-class bundle, instead
of carrying a one-off patch file.

Install (development checkout):

```bash
dsh plugin --profile sdk-minimal add file:/path/to/LINGOS-server/deploy/dsh/lingos-bundle
```

The bundle inserts `@deepseek-ai/dsh-mcp-client` with a stdio MCP server at:

```text
$LINGOS_ROOT/lib/lingos_mcp/server.py
```

Required runtime env:

- `LINGOS_MCP_SERVER` (absolute path to `lingos_mcp/server.py`)
- `LINGOS_ROOT` (default `/LINGOS`, optional)
- `LINGOS_WEB_URL` (default `http://127.0.0.1:8080`)
- `LINGOS_MCP_TOKEN` (same value in Web and MCP)
- `LINGOS_MCP_CLIENT` (optional audit identity)

This keeps LING OS out of DSH core: DSH updates independently, and LING OS only
owns this bundle + MCP server + Facade.
