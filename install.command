#!/bin/sh
# Orchestrator installation for macOS: double-click this file in Finder.
# It looks for Python 3.10 or newer and starts install.py. If Python is missing,
# it explains what to do and opens the official download page.

here=${0%/*}
[ "$here" = "$0" ] && here=.
cd "$here" || exit 1
here=$(pwd)
url=https://www.python.org/downloads/

finish() {
    echo
    printf 'Press Enter to close this window. '
    read -r answer || true
    exit "$1"
}

# Folders where the python.org installer and Homebrew put Python, even if not yet in PATH.
extra=${ORCH_PYTHON_DIRS-/Library/Frameworks/Python.framework/Versions/Current/bin:/opt/homebrew/bin:/usr/local/bin}
PATH=$PATH${extra:+:$extra}
export PATH

python=
old=
for candidate in python3.15 python3.14 python3.13 python3.12 python3.11 python3.10 python3; do
    found=$(command -v "$candidate" 2>/dev/null) || continue
    # On macOS without Apple's developer tools, /usr/bin/python3 only opens an installation window.
    # Only macOS has xcode-select (V31): on Linux /usr/bin/python3 is a normal Python.
    if [ "$found" = /usr/bin/python3 ] && [ "$(uname -s 2>/dev/null)" = Darwin ] \
            && ! xcode-select -p >/dev/null 2>&1; then
        continue
    fi
    if "$found" -c 'import sys; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1; then
        python=$found
        break
    fi
    old=$found
done

if [ -z "$python" ]; then
    echo
    if [ -n "$old" ]; then
        echo "Orchestrator needs Python 3.10 or newer. The Python on this Mac is too old."
    else
        echo "Python is not installed. Orchestrator needs Python 3.10 or newer."
    fi
    echo "1. The download page opens now: $url"
    echo "2. Download and install the latest Python for macOS."
    echo "3. Double-click install.command again."
    open "$url" >/dev/null 2>&1 || echo "Open this address in your browser: $url"
    finish 1
fi

"$python" "$here/install.py" "$@"
finish $?
