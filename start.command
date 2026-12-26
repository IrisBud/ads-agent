#!/bin/sh
# Starts Ads Agent. Double-click it on a Mac, or type in a terminal window:
#
#     sh start.command
#
# Other commands work the same way, for example: sh start.command apply
#
# The first start downloads Python and a few free libraries into the folder ".tools" next to
# this file. Nothing else on this computer is changed. Every download is checked against a
# fingerprint that is written down here, in uv.lock or in uv itself.
set -eu
unset VIRTUAL_ENV PYTHONHOME PYTHONPATH

# uv fetches Python and exactly the libraries in uv.lock: https://docs.astral.sh/uv/
UV_VERSION=0.14.0
UV_INSTALLER_SHA256=1cf969be5fcc047c827961e3d01261692caa370a456a3c422cdb1e8baed247f3

here=$(cd "$(dirname "$0")" && pwd -P)
tools="$here/.tools"
uv="$tools/uv"
# Called from a folder this terminal may not read? Then work from the script's own folder.
/bin/pwd >/dev/null 2>&1 || cd "$here"

stop() {
  echo
  echo "$1"
  exit 1
} >&2

case $(uname -s) in
Darwin | Linux) ;;
*) stop "Ads Agent runs on a Mac or on Linux. Windows is planned." ;;
esac

if [ "$("$uv" --version 2>/dev/null | cut -d ' ' -f 2)" != "$UV_VERSION" ]; then
  echo "First start: getting Python and a few free libraries. This takes about a minute."
  echo "They go into this folder and nowhere else: $tools"
  mkdir -p "$tools"
  installer="$tools/uv-installer.sh"
  curl -LsSf -o "$installer" "https://astral.sh/uv/$UV_VERSION/install.sh" ||
    stop "The download didn't work. Check your internet connection, then start again."
  found=$( (shasum -a 256 "$installer" || sha256sum "$installer") 2>/dev/null | cut -d ' ' -f 1)
  [ "$found" = "$UV_INSTALLER_SHA256" ] ||
    stop "The download isn't the file it should be, so it was not used. Please report this."
  UV_UNMANAGED_INSTALL="$tools" UV_PRINT_QUIET=1 sh "$installer" ||
    stop "That didn't work. Check your internet connection, then start again."
  rm "$installer"
fi

export UV_NO_CONFIG=1
export UV_CACHE_DIR="$tools/cache"
export UV_PROJECT_ENVIRONMENT="$tools/env"
export UV_PYTHON=3.13
export UV_PYTHON_INSTALL_DIR="$tools/python"
export UV_PYTHON_INSTALL_BIN=0
export UV_PYTHON_PREFERENCE=only-managed

# The setup writes down which AI model's library to add (see agents/library.py).
model=$(cat "$tools/model" 2>/dev/null || true)

export ADS_AGENT_START="$here/start.command"
[ $# -gt 0 ] || set -- start
exec "$uv" run --project "$here" --frozen --no-dev ${model:+--extra "$model"} ads-agent "$@"
