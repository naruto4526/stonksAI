# syntax=docker/dockerfile:1
# The trading service. From the repository root:
#   docker compose build trader       build it (the unit tests run as part of the build)
#   docker compose up -d trader       start it, after postgres and init

# Stage 1: Maven and Java 25 compile the code, run the unit tests and package the jar.
FROM maven:3-eclipse-temurin-25 AS build
WORKDIR /build
COPY pom.xml ./
COPY src ./src
# The cache mount keeps Maven's downloads between builds, so only the first build fetches them all.
RUN --mount=type=cache,target=/root/.m2 mvn -B -ntp package

# Stage 2: only the Java runtime and the jar.
FROM eclipse-temurin:25-jre
# curl, for the health check in docker-compose.yml
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*
# A non-root user, as for the decision service's image
RUN useradd --create-home --uid 10001 app
WORKDIR /app
COPY --from=build /build/target/trading-service.jar /app/trading-service.jar
USER app
EXPOSE 8080
# exec form: Java is process 1 and receives Docker's SIGTERM itself, then shuts down cleanly.
# Log times in India's time zone; the market rules use it explicitly either way.
ENTRYPOINT ["java", "-Duser.timezone=Asia/Kolkata", "-jar", "/app/trading-service.jar"]
