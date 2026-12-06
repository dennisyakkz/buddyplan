# The version shown in the admin (REQ-BE-073). A release build passes it as build args (the publish
# workflow); a build of main (Coolify) has no git history in this context, so this stage asks GitHub.
FROM python:3.11-slim AS buildinfo
ARG BUDDYPLAN_GITHUB_REPO=dennisyakkz/buddyplan
# Changes with every commit on main, so Docker runs this stage again after every merge.
ADD https://api.github.com/repos/${BUDDYPLAN_GITHUB_REPO}/commits/main /tmp/main.json
COPY scripts/build_info_github.py /tmp/build_info_github.py
ARG BUDDYPLAN_BUILD_VERSION=""
ARG SOURCE_COMMIT=""
RUN if [ -n "$BUDDYPLAN_BUILD_VERSION" ]; then echo '{}' > /build_info.json; \
    else python /tmp/build_info_github.py "$BUDDYPLAN_GITHUB_REPO" /tmp/main.json "$SOURCE_COMMIT" > /build_info.json; fi

FROM python:3.11-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY alembic.ini .
COPY alembic ./alembic
COPY app ./app
COPY --from=buildinfo /build_info.json ./build_info.json

RUN mkdir -p /data

ENV DATABASE_PATH=/data/buddyplan.db
ENV TZ=Europe/Amsterdam

# A release's version (REQ-BE-073), set by the publish workflow from scripts/build_info.py.
ARG BUDDYPLAN_BUILD_VERSION=""
ARG BUDDYPLAN_BUILD_BETA=""
ARG BUDDYPLAN_BUILD_DATE=""
ENV BUDDYPLAN_BUILD_VERSION=$BUDDYPLAN_BUILD_VERSION \
    BUDDYPLAN_BUILD_BETA=$BUDDYPLAN_BUILD_BETA \
    BUDDYPLAN_BUILD_DATE=$BUDDYPLAN_BUILD_DATE

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
