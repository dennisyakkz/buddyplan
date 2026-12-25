# echo_dashboard

The Buddyplan wall dashboard, ported from `../dashboard_app` (Kotlin, Android) to Go. It runs on an
**Echo Show 8 2nd gen** under TECHO5, a replacement OS. The OS is a fork maintained in its own
repository, `github.com/dennisyakkz/techo5`, by another session. This module is only the app.

## The boundary with the OS

- `PROTOCOL.md` is the **only** interface with the device. It is a copy of the OS repository's
  `docs/app-screen-protocol.md`.
  - Never edit it by hand, and never assume the device offers anything it doesn't describe.
  - `tools/sync_protocol.sh <tag>` writes it from techo5 at that tag and pins the commit in
    `PROTOCOL.ref`. `tools/sync_protocol.sh --check` (in CI) fails when the copy differs from the pin.
  - The OS side changes the protocol first, in a techo5 tag. The app takes it over only from a tag,
    together with the code and requirements that depend on it.

## Talking to the OS side

Requests and questions between this app and the TECHO5 OS go through the **private** repository
`dennisyakkz/buddyplan-techo5-requests`. They never go as files the user carries, and never in the
public repositories. Its README has the workflow and the labels.

- **At the start of each session** in `echo_dashboard/`, list the open issues there:
  ```
  gh issue list -R dennisyakkz/buddyplan-techo5-requests --state all --limit 20
  ```
  Tell the user about:
  - new `os-request` issues and new comments;
  - `app-request` issues the OS side closed. Those usually mean a new protocol tag to take over with
    `tools/sync_protocol.sh`.
- **When the app needs something new from the OS:**
  1. Write the issue with label `app-request`, in English, self-contained: what, why, the proposed
     protocol text, the rollout order, and everything the OS side needs to build it.
  2. Show it to the user and get their agreement **before** creating it.
  3. Note the issue in the requirement that waits on it (as for REQ-ECH-021).
- **Answering the OS side:** comment on the issue. Follow `os-request` issues only after the user
  agrees.
- Nothing secret or personal in issues: no device address, tokens, keys or real names.
- When the OS closes a request, take the tag over with the sync script. Then adapt the code and
  requirements, and comment on the issue with the app's commit or PR.
- `internal/host` implements PROTOCOL.md from the app's side, and knows nothing about Buddyplan. Keep it
  that way. Change it only together with a new copy of PROTOCOL.md.
- In short, the device:
  - starts `bin/app` (this program) from `/data/techo5-app/`, with `TECHO5_APP_*` in the environment;
  - connects to the app's socket while the dashboard page is up;
  - sends touches (`tap`, or `down`/`move`/`up`) and keys;
  - shows what the app draws.

  The app draws every pixel itself, sending raw RGBA rectangles. On every new connection it sends the
  whole screen.
- The left, top and right screen edges are the OS's gestures. Keep controls clear of the outer ~20 px.

## The glance file is a contract with the OS

The device's home screen cards show Buddyplan tasks and agenda items from `glance.json`, which the app
writes in `TECHO5_APP_SHARE` (REQ-ECH-021, requested in issue 2 of
`dennisyakkz/buddyplan-techo5-requests`). The OS reads it and builds its own integration on it.
The format is fixed in PROTOCOL.md, not in this repo.

- Never let the OS read `cache.json` or `settings.json`. The glance file is written from the cache by
  its own code (`internal/glance`). That way the cache format can change without the OS noticing,
  *as long as the glance file stays the same*.
- **Whenever a change could alter what lands in `glance.json`, tell the user explicitly, in the
  summary, that the OS integration has to be adapted.** Say what changed, and propose the `app-request`
  issue that tells the OS side (see "Talking to the OS side"). This covers changes to:
  - the glance writer;
  - the cache format (`store.Cache`, the models in `internal/data`);
  - the sync window;
  - the backend fields the app caches;
  - filtering, ordering or colours.

  It applies to a field added, removed, renamed, no longer filled in or meaning something else, and
  to a change in when the file is written. The golden file in `internal/glance/testdata` changing is
  the sign.
- A change that breaks a reader needs a new `format` number, written in the OS's protocol first. Until
  the OS reads the new format, keep writing the old one.

## Device facts

- The screen is 1280×800 landscape on a Show 8 and 960×480 on a Show 5. Take the size from the hello,
  never a constant. Both have about 190 pixels per inch, so the Show 5 keeps the same text and control
  sizes and only lays out differently (`compact` in `internal/app/dashboard.go`, REQ-ECH-019).
- Touch only, so there is no hover and no right click.
- Text input goes through the device's keyboard (`Conn.Keyboard`). It sends one character at a time.
- Build:
  ```
  GOOS=linux GOARCH=arm GOARM=7 CGO_ENABLED=0 go build -o bin/buddyplan-echo ./cmd/buddyplan-echo
  ```
  The athena's kernel is 32-bit. No cgo: the binary must be static.
- The app runs as root, in `TECHO5_APP_DATA`, which is also `$HOME`.
  - Settings, the login token and the offline cache live there.
  - That directory survives OS updates and reboots, and nothing else touches it.
- The network is the device's Wi-Fi. The OS owns Wi-Fi, sound and the device's own settings.
- The OS also keeps the clock right and sets the local time zone, and it has a CA certificate bundle
  (the user's decision, 2026-12-03; PROTOCOL.md doesn't say so yet). So the app uses `time.Now()`
  in `time.Local` and Go's system certificates, and carries no time zone data or certificates of its
  own.

## Decisions the user made (2026-12-03)

- **Settings are typed on the device, as in the tablet app.** The backend URL and the login are typed
  with the device's keyboard.
  - There is no pairing code for now.
  - Neither app has a compiled-in backend URL (root CLAUDE.md), and this one doesn't either.
- **Updates come from the backend, through an endpoint of its own for the Echo app.** It is to be
  designed, like `/api/app/dashboard-upgrade` for the APK. The app:
  - asks the endpoint;
  - downloads the new version and verifies it, with a hash and a signature it trusts;
  - writes it to `TECHO5_APP_NEW` (write beside it, then rename);
  - exits with code 75.

  The OS puts it in place and rolls back a version that dies within 2 minutes.
  - Never install a version whose SHA-256 is in `TECHO5_APP_ROLLED_BACK`.
  - The OS does not verify where a binary came from, so that is the app's job.
- **The settings PIN stays, as on the tablet** (REQ-DSH-011, REQ-ECH-014): only who knows it opens
  the settings. Behind it come the app's settings first, with a button to the OS's settings
  (REQ-DSH-013). The app cannot open those under protocols 1 to 3: REQ-ECH-015 waits for a protocol change
  the user takes to the OS session.
- **Updates are confirmed once in the app, then installed at once** (REQ-ECH-030), where the tablet
  has Android's installer confirm a second time.
- **The Echo Show 8 (1280×800) and, since 2026-12-09, the Echo Show 5 (960×480)** (REQ-ECH-003).
  Another size gets a problem message. On the Show 5 the agenda shows three days from today instead of
  a week, moving three days at a time (REQ-ECH-007).
- **The version follows the rest of Buddyplan.** `internal/version/version.go` is set by
  `scripts/bump_version.py` like the other apps' versions.

## Porting dashboard_app

| Port | Drop (Android only) |
|---|---|
| API client (`data/api`), models, `DashboardSyncManager` (etag poll every minute, retry backoff), cache (Room becomes a JSON file in the data dir), `WeekDates`, `ColorPalette`, `DayTracker`, task approval, and the unit tests in `app/src/test` | APK self-update (`DashboardUpgradeManager`, install receivers, `InstallConfirmActivity`), the Apps launcher tab, `BatteryInfoReader` |
| Screens: to-do list, week calendar (prev/today/next, swipe), day view, task popup with "Klaar", analog clock, connection status, settings (connection/login, users and colors, dark mode) | |

- Draw with `image/draw` and `golang.org/x/image/font/opentype`. The brand fonts are in
  `internal/ui/fonts` (from `dashboard_app/app/src/main/res/font`). Colors come from
  `brand/brandbook.md`.
- All user-facing text is Dutch.
- Test screens off-device by rendering them to PNG, for example golden-image tests in
  `internal/ui/testdata`.

## Developing

From this directory:

```
go vet ./... && go test ./... && gofmt -l .
```

`gofmt -l` must print nothing.

To run it like the device does, get the OS's fake once and run the app under it:

```
git clone https://github.com/dennisyakkz/techo5 /tmp/techo5
(cd /tmp/techo5/echod && go build -o ~/.local/bin/techo5-app-fake ./cmd/techo5-app-fake)

go build -o bin/buddyplan-echo ./cmd/buddyplan-echo
techo5-app-fake -app ./bin/buddyplan-echo        # then open http://127.0.0.1:8080
```

The fake:
- runs the OS's own supervisor;
- shows the screen in the browser, where a click is a tap, a drag is down/move/up, and the browser's
  keyboard stands in for the device's;
- logs what the device would refuse.

Its output is in `app-fake/app.log`. Add `-size 960x480` for a Show 5. Check both sizes after a layout change.

To try it on the device, ask the user for the device's address. Never put it in the repo. Then copy the
ARM build as in PROTOCOL.md, "Files".

## Work still to do, in order

1. **Requirements first** (`.claude/rules/requirements-first.md`): done as Draft in
   `docs/requirements/dashboard/echo_show.sdoc` (`REQ-ECH-`), below the generic dashboard
   requirements in `generic.sdoc` (`REQ-DSH-`). Verifications are in
   `docs/verifications/dashboard/echo_show.sdoc`. Add a `VER-ECH-` verification for each generic
   requirement as the part that meets it is built, and fill in the test names. Get the user's
   agreement on the Draft requirements before writing code.
2. ~~Data layer and its tests~~: done in `internal/data`, `palette`, `api`, `store`, `repo` and
   `syncer`; `internal/fakeserver` stands in for the backend in tests. Test comments name the
   `VER-ECH-` they belong to (`VER-ECH-1nn` verifies `REQ-DSH-0nn`). Not yet wired into `main`.
3. ~~Settings and login~~: done in `internal/ui` and `internal/app` (`settings.go`, `pin.go`), with
   tests that act as the device over a real socket (`device_test.go`, `settings_test.go`). The tab
   'Updates' shows only the version until step 5.
4. ~~The screens~~: done in `internal/app/dashboard.go`, with tests in `dashboard_test.go`. The task
   icons come from `tools/gen_icons.py` (a cut-down Material Symbols font and the waste bin PNGs in
   `internal/ui/icons`); run it again when the icon list changes. Lists that don't fit go in pages
   (REQ-ECH-018).
5. ~~Self-update~~: done, from the GitHub release of the server's version (REQ-DSH-050, REQ-ECH-030,
   REQ-BE-076, REQ-BE-077). The app asks `GET /api/app/version`, downloads
   `https://github.com/dennisyakkz/buddyplan/releases/download/vX.Y.Z/manifest.json` and its `.sig`,
   accepts the manifest only with a valid Ed25519 signature, then downloads `buddyplan-echo-X.Y.Z` and
   checks size and sha256 against it (`internal/update`, `internal/app/updates.go`). It checks by
   itself after a sync, at most hourly, and asks over any screen.
   - The signing key is Ed25519. The private key is `~/.config/buddyplan/echo-release.key` on the
     maintainer's machine, never in the repo. The public key is in `internal/update/key.go`.
   - A new key means a new `key.go`. Devices on the old version then refuse releases signed with the
     new key, so they must be updated by hand once (PROTOCOL.md, "Files").
   - `scripts/release_apps.sh X.Y.Z --upload` builds and signs the release files and uploads them
     (`cmd/echo-release manifest`); `/release` calls it.
   - The older path (`cmd/echo-release pack`, the backend's upgrades page and `/api/app/echo-upgrade*`)
     stays for one release so the installed apps can move over; it is removed in the release after.
6. CI: an `echo` job in `.github/workflows/app-tests.yml` runs vet, test, gofmt and the ARM build on
   PRs. Releases are built locally, not in CI, so the keys never go to GitHub.
7. ~~Glance file for the home screen~~: done for protocol 2 (techo5 `v1.6.63.2`), REQ-ECH-021. The
   app speaks protocols 1 to 7 (`internal/host`), and `internal/glance` writes `share/glance.json` from
   the cache (`internal/app/glance.go`). The golden file is `internal/glance/testdata/glance.golden.json`
   (`go test ./internal/glance -run TestGlanceGolden -update`).
8. ~~Voice login for the OS~~: done for protocol 3 (techo5 `v1.6.63.4`), REQ-ECH-040. `internal/auth`
   writes `share/auth.json` (mode 0600) with a voice token from `POST /api/app/voice-token`, renewed at
   half its life (`internal/app/voice.go`). Like the glance file, `auth.json` is a contract with the OS:
   report any change to it.
9. ~~Protocol 4~~ (techo5 `v1.6.63.7`): only `bp_voice` in the voice server's `response.done`, sent by
   the backend (REQ-BE-132). Nothing changed for the app beyond accepting the version 4 hello.
10. ~~Protocol 5~~ (techo5 `v1.6.63.9`): the access file, REQ-ECH-060. `internal/access` writes
   `share/access.json` (mode 0600) with the SSH switch and keys the backend sets for this device
   (`GET /api/app/device-access`, REQ-BE-162), only when the revision changed (`internal/app/access.go`).
   Logout or another server removes it. Like `glance.json` and `auth.json`, it is a contract with the OS.
11. ~~Protocol 6~~ (techo5 `v1.6.63.10`): the look, REQ-ECH-051. The app draws in the device's light or
   dark look (`look` in the hello and `look` messages) and hides its own 'Donkere modus' switch.
12. Protocol 7 (techo5 `v1.6.63.11`): announcements, for REQ-ECH-070. `internal/announce` writes
   `share/announce/<id>.json` with a WAV beside it and reads back `<id>.result.json`. The app keeps at
   most 3 waiting itself. Like the other share files, the announcement files are a contract with the OS.
   `internal/app/announce.go` fetches the backend's 'now', reminders and 'Lukt het?' (`bp-<id>`), with
   their speech, and reports the results; steps are read out quietly (`app-step-...`).
13. Task guidance (E1), REQ-DSH-060 .. 063: `internal/app/guidance.go` polls `GET /api/guidance` every
   5 s and draws the 'now' card on top of the tasks, the full 'now' screen, the steps, 'Later',
   'Lukt het?', 'Lukt niet' and the compliment, over the dashboard (`drawGuidance` in `Frame`).
