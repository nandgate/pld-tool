#!/bin/bash
# container-make.sh <make goal>...   (run from the project folder)
#
# Runs `make <goal>...` for the project in the current folder inside a fresh
# yosys-dev container that exits when make does. project.mk calls this for every
# build goal typed on the host, so nobody types `docker exec`.
#
# The container sees exactly two folders, at fixed paths:
#   the project (the folder make was run in)  ->  /project
#   the tool (this repo), READ-ONLY           ->  /tool
# Nothing about the host -- its OS, the user's name, where either folder lives --
# reaches the build, and a project build cannot modify the tool. A project's
# files must therefore all be inside its own folder.

IMAGE=yosys-dev
tool="$(cd "$(dirname "$0")/.." && pwd)"

if ! command -v docker >/dev/null 2>&1; then
    echo "make: docker is not installed, and the build runs in the $IMAGE image." >&2
    exit 1
fi
if ! docker info >/dev/null 2>&1; then
    echo "make: docker is not running (start Docker Desktop, or the docker service)." >&2
    exit 1
fi
if ! docker image inspect "$IMAGE" >/dev/null 2>&1; then
    echo "make: there is no $IMAGE image. Build it once with:" >&2
    echo "    $tool/docker/yosys.sh build" >&2
    exit 1
fi

# The flags the host's make was given that mean something here too (`make -B`
# must rebuild in the container, not just on the host). make 3.81 spells them
# "kB", "s -- VAR=x" or " --jobserver-fds=3,4 -j -B"; make 4 much the same.
flags=
for w in $MAKEFLAGS; do
    [ "$w" = -- ] && break
    case "$w" in --*) continue ;; esac
    flags="$flags$(printf %s "${w#-}" | tr -cd 'Bkis')"
done
[ -n "$flags" ] && flags="-$flags"

# -t only with a terminal: it is what lets Ctrl-C stop make inside the container,
# and docker refuses it when stdin is not a terminal (a script, a pipe).
tty=; [ -t 0 ] && tty=-t
echo "[container] make $flags $*"
# --user: build/ files belong to whoever ran make, on any host. HOME: that user
# has no home in the image.
exec docker run --rm --init -i $tty \
    --user "$(id -u):$(id -g)" -e HOME=/tmp \
    -v "$(pwd):/project" -v "$tool:/tool:ro" -w /project \
    "$IMAGE" make $flags PLD_TOOL=/tool "$@"
