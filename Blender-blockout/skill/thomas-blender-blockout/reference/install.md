# Getting Claude connected to Blender

Read this when the Blender tool is missing or cannot reach Blender, and walk the user through the part that is not done. Check each step with them in order. If they downloaded the setup pack this skill came with, its `install.sh` does parts 2 and 3 for them.

## 1. The MCP add-on in Blender

1. Blender 5.1 or newer, the official build from blender.org (tested with 5.2 LTS).
2. Edit, Preferences, System: "Allow Online Access" is on. The add-on does not start without it.
3. Preferences, Get Extensions, Repositories (the small menu at the top right), add a remote repository: `https://lab.blender.org/`.
4. Search Get Extensions for "MCP" (maintainer Blender Lab), install it and enable it.
5. In the add-on's preferences: note the port (9876 by default) and switch on auto start. If it shows an error, read it to the user; the usual causes are online access being off or the port being used by another program.

## 2. The MCP server

This is the official Blender Lab server, source at https://projects.blender.org/lab/blender_mcp, guide at https://www.blender.org/lab/mcp-server/. It is not the unofficial "blender-mcp" package on PyPI; use the source above.

It needs Python 3.10 or newer. The easiest way on a Mac is uv, which brings its own Python:

1. Install uv, if `uv --version` does not answer: `curl -LsSf https://astral.sh/uv/install.sh | sh`, then open a new terminal.
2. Install the server: `uv tool install "git+https://projects.blender.org/lab/blender_mcp.git#subdirectory=mcp"`. This gives the command `blender-mcp` in `~/.local/bin`.
3. Add it to Claude as a server named `blender`, for every folder: `claude mcp add --scope user blender -- ~/.local/bin/blender-mcp`. Without the `claude` command, put a file named `.mcp.json` in the project folder:

   ```json
   {"mcpServers": {"blender": {"type": "stdio", "command": "${HOME}/.local/bin/blender-mcp", "args": []}}}
   ```

   Claude asks once to allow the project's server; say yes.
4. If the port in Blender is not 9876, give the server the same number with `BLENDER_MCP_PORT` (`claude mcp add --scope user -e BLENDER_MCP_PORT=9877 blender -- ~/.local/bin/blender-mcp`, or an `"env"` entry in `.mcp.json`).
5. The user starts a new chat, so the tool is loaded.

On Windows the same steps work in PowerShell: uv installs with `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"` and the command is `%USERPROFILE%\.local\bin\blender-mcp.exe`.

## 3. Check

The tool is listed as `mcp__<server name>__execute_blender_code`, for example `mcp__blender__execute_blender_code`. With Blender open, run `result = run.doctor()` through it. If the call cannot connect: Blender is not open, the add-on's server is not started (Preferences, Add-ons, MCP, Start), or the two ports differ.
