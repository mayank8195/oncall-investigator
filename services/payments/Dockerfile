# The payments image, built in two stages.
# Built from this folder:  docker build services/payments

# Stage 1: compile and package. Needs the full JDK and Maven.
FROM eclipse-temurin:21.0.12.1_1-jdk-noble AS build
WORKDIR /build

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

# The OpenTelemetry Java agent: instruments the app from outside, the Java
# counterpart of opentelemetry-instrument. Pinned by version and by checksum,
# so a download that is not exactly this file fails the build. Mode 644:
# readable by everyone, changeable only by root (a file ADD downloads is
# otherwise readable by root alone). It goes in /app, which already exists,
# because a folder that ADD creates gets the same 644, and a folder without
# the execute bit cannot be entered.
ADD --checksum=sha256:da44154cea128257779c8a782b9651fd7c0c6aa177cd3810f9a867ac8509555d --chmod=644 \
    https://repo1.maven.org/maven2/io/opentelemetry/javaagent/opentelemetry-javaagent/2.34.0/opentelemetry-javaagent-2.34.0.jar \
    opentelemetry-javaagent.jar

COPY --from=build /build/target/payments-0.1.0.jar app.jar
USER app

EXPOSE 8080
# -javaagent:        load the agent before the app; its settings come from OTEL_* variables
# MaxRAMPercentage:  let the heap use up to 60% of the container's memory limit
ENTRYPOINT ["java", "-javaagent:opentelemetry-javaagent.jar", "-XX:MaxRAMPercentage=60", "-jar", "app.jar"]
