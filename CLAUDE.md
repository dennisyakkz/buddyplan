# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Buddyplan (formerly "fiona"; the folder, APK names and some local files still use the old name) is a family planner with four parts:
- `backend/`: FastAPI + SQLAlchemy + SQLite + Alembic. It serves the Jinja2 web admin (cookie `buddyplan_session`) and the REST API under `/api` (Bearer tokens from `POST /api/auth/login`).
- `mobile_app/`: a Flutter app (Riverpod, Dio, Drift offline cache).
- `dashboard_app/`: a **native Kotlin Android** app for the wall tablet (Views/XML, Room, Retrofit). It is not Flutter.
- `echo_dashboard/`: the same wall dashboard in **Go**, for an Echo Show running the TECHO5 OS fork. It is its own Go module; read `echo_dashboard/CLAUDE.md` before working in it.

Neither app has a compiled-in backend URL. The user enters it in each app's settings.

## Git
- Work on feature branches and merge through PRs. Don't commit directly to `main`.
- Commit messages are one short imperative sentence ending in a period, e.g. `Fix agenda colors, times, edit flow, and false offline banner.`
- Never commit APKs (`*.apk` is gitignored).
- APKs are signed with a keystore outside the repo, configured through `BUDDYPLAN_KEYSTORE*` / `BUDDYPLAN_KEY_*` in `~/.gradle/gradle.properties` (see README). Never commit keystores or passwords: the repo is public.
- Echo Show releases and the release manifest are signed with an Ed25519 key outside the repo (`~/.config/buddyplan/echo-release.key`, or `BUDDYPLAN_ECHO_RELEASE_KEY`). Only its public half is in `echo_dashboard/internal/update/key.go`.
- The wall dashboards update from the GitHub Release of their server's version. `scripts/release_apps.sh X.Y.Z --upload` builds, signs and attaches their files locally; `/release` runs it before publishing.

## Backend
- Run it locally with `cd backend && docker compose up --build` (port 8000, reads `backend/.env`).
- The code does not load `.env`, so a bare `uvicorn` run needs the env vars exported or `BUDDYPLAN_DEV=1`.
- `SESSION_SECRET_KEY` and `TOKEN_PEPPER` are required unless `BUDDYPLAN_DEV=1`. Rotating `TOKEN_PEPPER` logs out every device.
- Alembic migrations run automatically at startup (`app/services/migrate.py`), and `seed_database` runs on every start.
- Migrations are hand-numbered (`00N_name.py`, with `revision` equal to the file stem) and must use `op.batch_alter_table` because the database is SQLite. Use `/new-migration`.
- `001_initial_schema` runs `Base.metadata.create_all` from the *current* models, so a fresh database already contains later columns. Later migrations must check that a column or table exists before adding it (see `003_person_profile_color.py`).
- Templates reference local scripts and stylesheets with `{{ static_url('js/x.js') }}` (content-hashed URL), never a bare `/static/...` path or a hand-bumped `?v=`, or browsers keep stale copies after an update.
- Tailwind CSS is prebuilt. After changing templates, JS class names or `tailwind.config.js`, run `npm run build:css` in `backend/` and commit `app/static/css/tailwind.css`. The Docker image has no Node step.
- Lint and format with `ruff` (configured in `backend/ruff.toml`). CI (`.github/workflows/backend-tests.yml`, Python 3.11) fails PRs on `ruff check`, `ruff format --check` or `pytest`.
- Target Python 3.11 (Docker, CI and `ruff.toml`); the local venv may be newer, so avoid 3.12+ syntax and stdlib features.
- All env vars are listed in `backend/.env.example`. `BUDDYPLAN_ADMIN_USERNAME`/`_PASSWORD`/`_NAME` bootstrap the admin and skip `/setup`.
- Tests: `pip install -r requirements-dev.txt`, then `pytest` in `backend/` (single test: `pytest tests/test_tasks.py::test_task_lifecycle`). `tests/conftest.py` points the app at a temporary SQLite DB *before* importing `app`, because `app.main` migrates and seeds at import time. Use the `make_user` fixture for users and `admin_headers` for authenticated API calls; `persons.name` is unique. APScheduler does not run in tests.

## Mobile app
- Use Flutter 3.38.x (`pubspec.lock` was resolved with it; newer Flutter rewrites the lockfile). Run `flutter pub get --enforce-lockfile`, `flutter analyze --no-fatal-infos` and `flutter test`. The app itself can't be pumped in widget tests (it needs SharedPreferences, Drift and the sync worker), so test logic directly.
- After changing Drift tables, run `dart run build_runner build --delete-conflicting-outputs` and commit `lib/data/local_database.g.dart`.

## Dashboard app
- `./gradlew assembleRelease` needs JDK 17+, the Android SDK and the signing key (see Git).
- JVM unit tests: `./gradlew testDebugUnitTest` (JUnit 4, in `app/src/test`). android.* calls return defaults there, so only test plain Kotlin logic.
- CI (`.github/workflows/app-tests.yml`) runs the mobile and dashboard tests on PRs.

## Requirements
- Formal requirements live in `docs/requirements/<backend|mobile|dashboard>/*.sdoc` (UIDs `REQ-BE-`, `REQ-MOB-`, `REQ-DSH-`) and how each is verified in `docs/verifications/<app>/*.sdoc` (`VER-...`, linked with a `Parent` relation and `ROLE: Verifies`). Format is StrictDoc 0.30 (`[[SECTION]]`, grammars imported as `@requirement` / `@verification` via `docs/strictdoc_config.py`).
- Backend requirements are split into one document per feature (`docs/requirements/backend/<feature>.sdoc`, each with a UID block of ten). `backend.sdoc` is the index: it lists the features and includes each file with `[DOCUMENT_FROM_FILE]`, so the export shows one document. `docs/verifications/backend/` mirrors the same file names. A new feature gets a requirements file and a verifications file, both added to their index.
- Dashboard requirements are split by device: `generic.sdoc` (`REQ-DSH-`, every dashboard) with `android_tablet.sdoc` (`REQ-TAB-`, `dashboard_app/`) and `echo_show.sdoc` (`REQ-ECH-`, `echo_dashboard/`) below it; a device requirement names the generic one it refines as `Parent`. `dashboard.sdoc` is the index. Verifications are per device (`VER-TAB-`, `VER-ECH-`), also for the generic requirements. UIDs are permanent, so REQ-DSH-040/042/043 and the older `VER-DSH-` kept theirs when they moved to the tablet files.
- Validate with `pip install -r docs/requirements-docs.txt` and `strictdoc export docs --output-dir /tmp/sdoc` (fails on unknown UIDs); `python docs/requirements_coverage.py` lists requirements without a verification. CI: `.github/workflows/requirements.yml`. Write requirements before new behaviour: see `.claude/rules/requirements-first.md`.

## Cross-cutting
- All user-facing text is **Dutch**, hardcoded with no l10n files. This includes backend error messages. Keep new strings in Dutch.
- The brand palette lives in `brand/brandbook.md` and is mirrored in `backend/tailwind.config.js`, `mobile_app/lib/ui/buddyplan_colors.dart`, `dashboard_app/app/src/main/res/values{,-night}/colors.xml` and `echo_dashboard/internal/ui`. Keep all of them in sync.
- Version numbers (mobile `pubspec.yaml`, dashboard `versionName`/`versionCode`, `echo_dashboard/internal/version`, `BUDDYPLAN_VERSION` in compose/README/docs) match the latest `vX.Y.Z` tag. Change them only with `scripts/bump_version.py` (`--check` verifies them).
- The material-icons JSON is duplicated in `backend/app/static/data/` and `mobile_app/assets/data/`. Update both copies.
- API changes affect all apps. The Echo dashboard uses the dashboard's endpoints. Check the mobile (`/api/mobile/*`, `/api/tasks`, `/api/task-approvals`, `/api/agenda`, `/api/app/*`, `/api/ai/*`, `/api/shopping/*`) and dashboard (`/api/dashboard*`, `/api/app/*`, `/api/mobile/tasks`, `/api/tasks/{id}/complete`) clients.

## Release
- Publishing a GitHub Release tagged `vX.Y.Z` triggers `.github/workflows/publish-backend.yml`, which pushes `ghcr.io/dennisyakkz/buddyplan-backend:X.Y.Z`.
- Production runs `backend/docker-compose.prod.yml` on OpenMediaVault (deploy steps in `docs/releases.md`). Use `/release`.
