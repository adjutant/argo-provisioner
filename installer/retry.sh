# Embedded in installer media. Only wrap repeatable package operations.
retry_install() {
    for attempt in 1 2 3; do
        if timeout -k 10 "$@"; then
            return 0
        else
            rc=$?
        fi
        echo "Install attempt $attempt/3 failed (exit $rc): $2" >&2
        if [ "$attempt" = 3 ]; then return "$rc"; fi
        sleep 5
    done
}
