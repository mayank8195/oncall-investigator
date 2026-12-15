# The payments image, built in two stages.
# Built from this folder:  docker build services/payments

# Stage 1: compile and package. Needs the full JDK and Maven.
# The official Maven image: the same Maven as the wrapper (3.9.16) on the same
# JDK (Temurin 21.0.12.1), already installed. The wrapper would download Maven
# during the build, and that download failed in CI again and again from 14 Dec
# 2026 (fast failures from GitHub's machines only; three tries didn't help)
# while the same address worked from the Mac. Pinned by digest, so the tag
# can't move under us
FROM maven:3.9.16-eclipse-temurin-21-noble@sha256:99e61abcff91a9b1333463bd8451fb18495d6eba9250ac66a338b518f8278320 AS build
WORKDIR /build

# The OpenTelemetry Java agent: instruments the app from outside, the Java
# counterpart of opentelemetry-instrument. Pinned by version and by checksum:
# only exactly this file is accepted. Downloaded here with retries, not with
# ADD, because CI received a different file now and then (four builds failed
# on the checksum in two days, three with the same wrong file, never
# reproducible on demand) and ADD cannot retry. GitHub's copy first (the same
# file, checked), Maven Central as the fallback; three tries each. Early in
# the stage, so a code change doesn't download it again.
ARG OTEL_AGENT_VERSION=2.34.0
ARG OTEL_AGENT_SHA256=da44154cea128257779c8a782b9651fd7c0c6aa177cd3810f9a867ac8509555d
RUN set -u; \
    for url in \
      "https://github.com/open-telemetry/opentelemetry-java-instrumentation/releases/download/v${OTEL_AGENT_VERSION}/opentelemetry-javaagent.jar" \
      "https://repo1.maven.org/maven2/io/opentelemetry/javaagent/opentelemetry-javaagent/${OTEL_AGENT_VERSION}/opentelemetry-javaagent-${OTEL_AGENT_VERSION}.jar"; do \
      for try in 1 2 3; do \
        if curl -fsSL --retry 2 -o agent.jar "$url" \
           && echo "${OTEL_AGENT_SHA256}  agent.jar" | sha256sum -c --status -; then \
          exit 0; \
        fi; \
        echo "try $try from $url: not the expected file ($(wc -c < agent.jar 2>/dev/null || echo 0) bytes, sha256 $(sha256sum agent.jar 2>/dev/null | cut -c1-16))"; \
        sleep 2; \
      done; \
    done; \
    exit 1

COPY maven-settings.xml pom.xml ./
COPY src src

# Tests run in CI and with `make test`, not during the image build.
# The cache mount keeps Maven's downloaded libraries between builds on this
# machine, without putting them in the image. -s: libraries from Google's
# mirror of Maven Central (maven-settings.xml says why)
RUN --mount=type=cache,target=/root/.m2 mvn -B -ntp -s maven-settings.xml package -DskipTests

# Stage 2: the image that runs. Only a Java runtime and the jar.
FROM eclipse-temurin:21.0.12.1_1-jre-noble

# Run as an ordinary user, not root
RUN useradd --system --no-create-home app
WORKDIR /app

# The agent from the build stage, checked there. Mode 644: readable by
# everyone, changeable only by root. It goes in /app, which already exists:
# a folder that COPY or ADD creates with --chmod gets the same 644, and a
# folder without the execute bit cannot be entered
COPY --from=build --chmod=644 /build/agent.jar opentelemetry-javaagent.jar
COPY --from=build /build/target/payments-0.1.0.jar app.jar
USER app

EXPOSE 8080
# -javaagent:        load the agent before the app; its settings come from OTEL_* variables
# MaxRAMPercentage:  let the heap use up to 50% of the container's memory limit.
#                    The rest is for the JVM's own memory (classes, threads, the
#                    agent, the collector's bookkeeping): at 60%, under heavy
#                    collection, the container came within 3 MB of its limit (D62)
# UseG1GC:           the G1 garbage collector, as most servers run (D51). Left to
#                    itself the JVM picks Serial here, only because the container
#                    is smaller than its idea of a server
# ExitOnOutOfMemoryError: when the heap runs out, exit, so Docker restarts the
#                    service. Without it the JVM kept running with some of its
#                    threads dead, and stopped answering requests (D62)
ENTRYPOINT ["java", "-javaagent:opentelemetry-javaagent.jar", "-XX:MaxRAMPercentage=50", "-XX:+UseG1GC", "-XX:+ExitOnOutOfMemoryError", "-jar", "app.jar"]
