FROM python:3.12.12-slim-bookworm@sha256:593bd06efe90efa80dc4eee3948be7c0fde4134606dd40d8dd8dbcade98e669c

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HOME=/tmp/cto-neuro-signals TZ=UTC
RUN apt-get update -qq && apt-get install -y --no-install-recommends \
    git=1:2.39.5-0+deb12u3 \
    openssh-client=1:9.2p1-2+deb12u10 \
    ca-certificates=20250419~deb12u2 \
    tzdata=2026f-0+deb12u1 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY collector/requirements.lock /app/collector/requirements.lock
RUN python -m pip install --no-cache-dir --no-deps -r /app/collector/requirements.lock \
    && python -m pip check
COPY collector /app/collector
COPY tests /app/tests
RUN python -m unittest discover -s /app/tests -v
ARG SIGNALS_UID=997
ARG SIGNALS_GID=988
RUN groupadd --gid "${SIGNALS_GID}" signals && useradd --system --uid "${SIGNALS_UID}" \
    --gid "${SIGNALS_GID}" --no-create-home --home-dir /tmp/cto-neuro-signals \
    --shell /usr/sbin/nologin signals
USER ${SIGNALS_UID}:${SIGNALS_GID}
WORKDIR /work
ENTRYPOINT ["python", "-u", "/app/collector/collect.py"]
CMD ["--root", "/work"]
