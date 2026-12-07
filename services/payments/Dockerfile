# The payments image, built in two stages.
# Built from this folder:  docker build services/payments

# Stage 1: compile and package. Needs the full JDK and Maven.
FROM eclipse-temurin:21.0.12.1_1-jdk-noble AS build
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

COPY mvnw pom.xml ./
COPY .mvn .mvn
COPY src src

# Tests run in CI and with `make test`, not during the image build.
# The cache mount keeps Maven's downloaded libraries between builds on this
# machine, without putting them in the image.
RUN --mount=type=cache,target=/root/.m2 ./mvnw -B -ntp package -DskipTests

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
# MaxRAMPercentage:  let the heap use up to 60% of the container's memory limit
ENTRYPOINT ["java", "-javaagent:opentelemetry-javaagent.jar", "-XX:MaxRAMPercentage=60", "-jar", "app.jar"]
