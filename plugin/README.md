# Antigravity Studio plugin

Native Antigravity plugin for the antigravity-studio MCP server: a skill, a director agent and the MCP server.

Recommended install (writes an absolute launcher, so GUI apps can find it):

    uvx antigravity-studio install-plugin --target antigravity

From a clone of the repository, with the Antigravity CLI:

    agy plugin validate --strict ./plugin
    agy plugin install ./plugin

The bundled mcp_config.json starts the server with uvx --from antigravity-studio==0.2.0 agstudio mcp.
