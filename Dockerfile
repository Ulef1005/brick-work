FROM python:3.15.2-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e AS builder

RUN apt-get update \
    && apt-get install -y --no-install-recommends g++ \
    && rm -rf /var/lib/apt/lists/*

# The pin is read from requirements.txt, so the wheel built here is the one the final stage's install finds
COPY requirements.txt .
RUN pip wheel --no-cache-dir --no-deps --wheel-dir /wheels "$(grep '^meshoptimizer==' requirements.txt)"

FROM python:3.15.2-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e

WORKDIR /app

# Copy requirements first (so pip install can be cached)
COPY requirements.txt .

# Pre-built wheels for sdist-only dependencies
COPY --from=builder /wheels /wheels
RUN pip install --no-cache-dir /wheels/meshoptimizer-*.whl && rm -rf /wheels

# Python library requirements
RUN pip install --no-cache-dir -r requirements.txt

# Brick Work
COPY . .

# One admin command, including for non-root container users
ENV PATH="/app/bin:${PATH}"

# Fetch official 3D set models from the LDraw OMR by default in the released image (#1099).
ENV BW_OMR_FETCH=1

# The code is owned by root and only readable by the app; the app writes only to /app/data (#65).
RUN chmod -R a+rX,go-w /app \
    && chmod +x entrypoint.sh \
    && groupadd --gid 1000 brickwork \
    && useradd --uid 1000 --gid 1000 --no-create-home --home-dir /app --shell /usr/sbin/nologin brickwork \
    && mkdir -p /app/data \
    && chown 1000:1000 /app/data

USER 1000:1000

# The MCP Registry checks this label against the name in server.json (#477).
LABEL io.modelcontextprotocol.server.name="io.github.Ulef1005/brick-work"

# The API health route answers without a token; the slim image has no curl.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ.get('BW_PORT', '3333') + '/api/v1/health', timeout=4)"

ENTRYPOINT ["./entrypoint.sh"]
