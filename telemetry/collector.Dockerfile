# The upstream otel/opentelemetry-collector-contrib image ships a dynamically
# linked (PIE) binary, but its minimal base is missing the ELF loader
# /lib64/ld-linux-x86-64.so.2 on this host, so `exec /otelcol-contrib` fails
# with "no such file or directory". We rehost the SAME pinned upstream binary
# on a glibc base so it runs, without changing the collector version.
ARG COLLECTOR_VERSION=0.116.0
FROM otel/opentelemetry-collector-contrib:${COLLECTOR_VERSION} AS upstream

FROM debian:12-slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates wget \
    && rm -rf /var/lib/apt/lists/*
COPY --from=upstream /otelcol-contrib /otelcol-contrib
ENTRYPOINT ["/otelcol-contrib"]
