#!/bin/sh
# Publish a tested snapshot. The development directory can change independently.
set -eu
umask 077
cd "$(dirname "$0")"
export CODEX_HOME="${CODEX_HOME:-$HOME/.codex}"
target="$CODEX_HOME/statusline"
command -v codex >/dev/null || { echo "Codex CLI is required." >&2; exit 1; }
if [ -L "$target" ] || [ -L "$target/statusline.py" ]; then
    echo "Expected a standalone installation, found a symbolic link." >&2
    exit 1
fi
mkdir -p "$target"
stage=$(mktemp -d "$target/.install.XXXXXXXX")
trap 'rm -f "$stage/statusline.py" "$stage/test_statusline.py" "$stage/previous.py"; rmdir "$stage"' EXIT

cp statusline.py test_statusline.py "$stage/"
(cd "$stage" && python3 -B -m unittest -q test_statusline)
# Use the same isolated interpreter options as the installed MCP server.
printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' |
    python3 -I -u "$stage/statusline.py" |
    python3 -I -c 'import json, sys
if json.load(sys.stdin)["result"]["tools"][0]["name"] != "statusline":
    sys.exit("Statusline discovery failed")'

if ! cmp -s "$stage/statusline.py" "$target/statusline.py"; then
    if [ -f "$target/statusline.py" ]; then
        cp "$target/statusline.py" "$stage/previous.py"
        mv -f "$stage/previous.py" "$target/previous.py"
    fi
    mv -f "$stage/statusline.py" "$target/statusline.py"
fi

# Let the Codex CLI update its own config once. Leave later user options alone.
if ! codex mcp get codex-statusline --json 2>/dev/null |
    python3 -I -c 'import json, sys
data = json.loads(sys.stdin.read() or "{}")
sys.exit(sys.argv[1] not in data.get("transport", {}).get("args", []))' "$target/statusline.py"
then
    codex mcp add codex-statusline -- python3 -I -u "$target/statusline.py"
fi
echo "Installed $target/statusline.py"
