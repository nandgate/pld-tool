#!/usr/bin/env bash
set -euo pipefail

IMAGE_NAME="yosys-dev"
CONTAINER_NAME="yosys-dev"
HOST_SHARE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CONTAINER_SHARE="/share"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

usage() {
    cat <<EOF
Usage: $(basename "$0") <command>

Commands:
    build      Build the Docker image ($IMAGE_NAME), then verify it
    start      Start the container ($CONTAINER_NAME), building image if needed
    stop       Stop and remove the container
    login      Exec a bash shell inside the running container
    status     Show container status, and whether the image is STALE
    doctor     Check the running container's toolchain actually works
    rebuild    Rebuild the image and restart the container
               (--no-cache to rebuild every layer from scratch)
    help       Show this help

Host mount: $HOST_SHARE  ->  $CONTAINER_SHARE
EOF
}

image_exists() {
    docker image inspect "$IMAGE_NAME" >/dev/null 2>&1
}

# -- staleness ---------------------------------------------------------------
# Editing the Dockerfile does nothing until the image is rebuilt, and `start`
# only builds when the image is MISSING, so a dependency "added" in the file
# would never exist in the container. So compare the two and say so out loud.

context_sum() {
    # A checksum of the build context (docker/, less this script). `build`
    # stamps it on the image; a different sum now means the image is stale.
    (cd "$SCRIPT_DIR" && find . -type f ! -name 'yosys.sh' | LC_ALL=C sort \
        | while read -r f; do printf '%s\n' "$f"; cat "$f"; done | cksum | cut -d' ' -f1)
}

image_stale() {
    local stamped
    stamped="$(docker image inspect -f '{{index .Config.Labels "context-sum"}}' "$IMAGE_NAME" 2>/dev/null)" || return 1
    [ "$stamped" != "$(context_sum)" ]
}

warn_if_stale() {
    if image_exists && image_stale; then
        cat >&2 <<EOF

  !! Image $IMAGE_NAME is STALE: docker/ has changed since it was built.
     Whatever you edited is NOT in the container yet.
         $0 rebuild

EOF
        return 1
    fi
    return 0
}

container_exists() {
    docker container inspect "$CONTAINER_NAME" >/dev/null 2>&1
}

container_running() {
    [ "$(docker container inspect -f '{{.State.Running}}' "$CONTAINER_NAME" 2>/dev/null || echo false)" = "true" ]
}

cmd_build() {
    echo "Building image $IMAGE_NAME..."
    # A failed build leaves the tag on the PREVIOUS image, so this is safe to
    # run against a working setup — never delete the old image first.
    docker build "$@" --label "context-sum=$(context_sum)" -t "$IMAGE_NAME" "$SCRIPT_DIR"
}

cmd_start() {
    if ! image_exists; then
        cmd_build
    fi
    warn_if_stale || true
    if container_running; then
        echo "Container $CONTAINER_NAME already running."
        return 0
    fi
    if container_exists; then
        echo "Starting existing container $CONTAINER_NAME..."
        docker start "$CONTAINER_NAME" >/dev/null
    else
        echo "Creating and starting container $CONTAINER_NAME..."
        # --user: what the container writes into the repo belongs to whoever
        # started it, on any host (the image's own user is uid 1000). HOME: that
        # user has no home in the image.
        docker run -d \
            --name "$CONTAINER_NAME" \
            --user "$(id -u):$(id -g)" -e HOME=/tmp \
            -v "$HOST_SHARE:$CONTAINER_SHARE" \
            -w "$CONTAINER_SHARE" \
            "$IMAGE_NAME" >/dev/null
    fi
    echo "Container is up. Use '$0 login' to enter."
}

cmd_stop() {
    if container_exists; then
        echo "Stopping container $CONTAINER_NAME..."
        docker stop "$CONTAINER_NAME" >/dev/null 2>&1 || true
        echo "Removing container $CONTAINER_NAME..."
        docker rm "$CONTAINER_NAME" >/dev/null 2>&1 || true
    else
        echo "Container $CONTAINER_NAME does not exist."
    fi
}

cmd_login() {
    if ! container_running; then
        echo "Container not running; starting it first..."
        cmd_start
    fi
    exec docker exec -it "$CONTAINER_NAME" /bin/bash
}

cmd_status() {
    if container_running; then
        echo "Status: RUNNING"
    elif container_exists; then
        echo "Status: STOPPED"
    else
        echo "Status: NOT CREATED"
    fi
    if image_exists; then
        local built
        built="$(docker image inspect -f '{{.Created}}' "$IMAGE_NAME" | cut -c1-19)"
        if image_stale; then
            echo "Image:  present but STALE ($IMAGE_NAME, built $built)"
        else
            echo "Image:  present, up to date ($IMAGE_NAME, built $built)"
        fi
    else
        echo "Image:  missing ($IMAGE_NAME)"
    fi
    if container_exists; then
        local mounted
        mounted="$(docker inspect -f '{{range .Mounts}}{{if eq .Destination "'"$CONTAINER_SHARE"'"}}{{.Source}}{{end}}{{end}}' "$CONTAINER_NAME")"
        echo "Mount:  $mounted -> $CONTAINER_SHARE"
        if [ "$mounted" != "$HOST_SHARE" ]; then
            echo "  !! The container has another copy of the repo at $CONTAINER_SHARE, not"
            echo "     $HOST_SHARE. '$0 stop', then 'start' from this copy."
        fi
    fi
    warn_if_stale || true
}

# Check the toolchain the container actually has, not the one the Dockerfile
# claims. Run automatically after every build.
cmd_doctor() {
    if ! container_running; then
        echo "Container not running; starting it first..."
        cmd_start
    fi
    local rc=0
    echo "Toolchain in $CONTAINER_NAME:"
    check() {  # check <label> <command...>
        local label="$1"; shift
        local out
        if out="$(docker exec "$CONTAINER_NAME" bash -lc "$*" 2>&1 | tail -1)"; then
            printf '  [ok]   %-12s %s\n' "$label" "$out"
        else
            printf '  [FAIL] %-12s %s\n' "$label" "$out"
            rc=1
        fi
    }
    check yosys     'yosys -V'
    check iverilog  'iverilog -V 2>/dev/null | head -1'
    check gtkwave   'command -v gtkwave'   # needs a DISPLAY to run; presence is the check
    check pb        'pb fuseconv 2>&1 | head -1; true'
    check bitarray  'python3 -c "import bitarray; print(bitarray.__version__)"'
    # The one that has bitten us: fit.py cannot place+route without z3.
    check z3        'python3 -c "import z3; print(z3.get_version_string())"'
    check "python3" 'command -v python3'
    if [ "$rc" -ne 0 ]; then
        echo
        echo "  Something above is missing. If you edited docker/, run: $0 rebuild" >&2
    fi
    warn_if_stale || true
    return "$rc"
}

cmd_rebuild() {
    # Build FIRST: if it fails, the old image keeps the tag and the container can
    # be restarted unchanged.
    cmd_build "$@"
    cmd_stop
    cmd_start
    cmd_doctor
}

main() {
    if [ $# -lt 1 ]; then
        usage
        exit 1
    fi
    local cmd="$1"; shift
    case "$cmd" in
        build)   cmd_build "$@" && cmd_doctor ;;
        start)   cmd_start ;;
        stop)    cmd_stop ;;
        login)   cmd_login ;;
        status)  cmd_status ;;
        doctor)  cmd_doctor ;;
        rebuild) cmd_rebuild "$@" ;;
        help|-h|--help) usage ;;
        *)
            echo "Unknown command: $cmd" >&2
            usage
            exit 1
            ;;
    esac
}

main "$@"
