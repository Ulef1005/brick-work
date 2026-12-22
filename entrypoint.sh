#!/usr/bin/env sh

# Host
if [ -z "$BW_HOST" ]
then
    export BW_HOST="0.0.0.0"
fi

# Port
if [ -z "$BW_PORT" ]
then
    export BW_PORT=3333
fi

# The app writes its database, keys and media under /app/data. A volume created by an older image,
# which ran as root, is root-owned: say how to fix it instead of failing later on the first write.
if [ -d /app/data ] && [ ! -w /app/data ]
then
    echo "Brick Work cannot write to /app/data (it runs as uid $(id -u))." >&2
    echo "On the host: sudo chown -R $(id -u):$(id -g) ./data   (the folder mounted at /app/data)" >&2
    exit 1
fi

if ! brickwork setup --if-missing
then
    echo "Brick Work setup failed; the server will not start." >&2
    exit 1
fi

# Trim old stored price replies once, before the server opens the collection (#1757). A failure never stops the start.
# SQLite may read SQLITE_TMPDIR only when it loads, so it is set here: VACUUM's temporary file belongs on the data volume.
if ! SQLITE_TMPDIR=/app/data brickwork trim-prices
then
    echo "Brick Work could not finish trimming stored price replies; the app starts anyway and tries again at the next start." >&2
fi

# Execute the WSGI server. The timeout is long because a catalogue build holds the only worker for minutes on a slow machine (#1742).
exec gunicorn --bind "${BW_HOST}:${BW_PORT}" "wsgi:application" --worker-class "gevent" --workers 1 --timeout 600 --limit-request-line 8190 --no-control-socket "$@"
