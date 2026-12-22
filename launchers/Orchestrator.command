#!/bin/sh
# Double-click launcher for macOS (Finder) and Linux (desktop icon): runs ork and keeps the
# window open until Enter is pressed. Extra arguments are passed to ork
# (the short name of the orchestrator command).
# Works from the engine folder or from its launchers/ subfolder, also through a symbolic link.

self=$0
while [ -L "$self" ]; do
    target=$(readlink "$self")
    case $target in
        /*) self=$target ;;
        *) self=$(dirname -- "$self")/$target ;;
    esac
done
here=$(CDPATH= cd -- "$(dirname -- "$self")" && pwd)
if [ -f "$here/orchestrator/__init__.py" ]; then
    engine=$here
else
    engine=$(CDPATH= cd -- "$here/.." && pwd)
fi

cd "$engine" || exit 1
sh "$engine/launchers/ork" "$@"
code=$?
echo
printf 'Press Enter to close this window. '
read -r answer || true
exit $code
