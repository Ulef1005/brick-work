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

# Take in a move file from the folder restore, before anything opens the database (#2044). It fails only when a stopped move can be neither finished nor undone.
if ! brickwork move take-in
then
    echo "Brick Work could not finish a stopped move; the server will not start. Do not delete the folders .take-in and replaced." >&2
    exit 1
fi
export BRICKWORK_TAKE_IN=done

if ! brickwork setup --if-missing
then
    echo "Brick Work setup failed; the server will not start." >&2
    exit 1
fi

# Trim old stored price replies once, before the server opens the collection (#1757). A failure never stops the start.
if ! brickwork trim-prices
then
    echo "Brick Work could not finish trimming stored price replies; the app starts anyway and tries again at the next start." >&2
fi

# Execute the WSGI server. A catalogue build no longer holds the worker, it runs in its own process (#2042); the long timeout covers other slow requests.
exec gunicorn --bind "${BW_HOST}:${BW_PORT}" "wsgi:application" --worker-class "gevent" --workers 1 --timeout 600 --limit-request-line 8190 --no-control-socket "$@"
