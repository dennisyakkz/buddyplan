#!/usr/bin/env bash
# Builds and signs the wall dashboards' files of release vX.Y.Z (REQ-BE-077) on the maintainer's
# machine, and with --upload attaches them to the GitHub Release vX.Y.Z (a draft until /release
# publishes it). The keys stay on this machine:
#   - the APK's signing key from ~/.gradle/gradle.properties (README, "APK signing");
#   - the Echo release key ~/.config/buddyplan/echo-release.key, or BUDDYPLAN_ECHO_RELEASE_KEY.
#
#   scripts/release_apps.sh X.Y.Z [--upload]
#
# It writes into a new temporary directory and prints it: release/ holds the files for GitHub,
# buddyplan-echo-X.Y.Z.zip is the Echo release file for the backend's upgrades page (only while the
# apps already installed still update from the server, REQ-ECH-032).
set -euo pipefail

version="${1:-}"
upload="${2:-}"
if [[ ! "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || [[ -n "$upload" && "$upload" != "--upload" ]]; then
  echo "usage: $0 X.Y.Z [--upload]" >&2
  exit 2
fi

root="$(cd "$(dirname "$0")/.." && pwd)"
python3 "$root/scripts/bump_version.py" --check "$version"

key_args=()
if [[ -z "${BUDDYPLAN_ECHO_RELEASE_KEY:-}" ]]; then
  key_args=(-key "$HOME/.config/buddyplan/echo-release.key")
fi

sdk="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$HOME/Android/Sdk}}"
aapt2="$(ls -d "$sdk"/build-tools/*/aapt2 2>/dev/null | sort -V | tail -1)"
if [[ -z "$aapt2" ]]; then
  echo "aapt2 not found under $sdk/build-tools: set ANDROID_HOME" >&2
  exit 1
fi

out="$(mktemp -d -t buddyplan-release-XXXXXX)"

echo "== Echo Show program (32-bit ARM)"
(cd "$root/echo_dashboard" &&
  GOOS=linux GOARCH=arm GOARM=7 CGO_ENABLED=0 go build -trimpath -o "$out/buddyplan-echo" ./cmd/buddyplan-echo)

echo "== Wall tablet APK (signed release)"
(cd "$root/dashboard_app" && ./gradlew -q assembleRelease)
apk="$root/dashboard_app/app/build/outputs/apk/release/app-release.apk"
badging="$("$aapt2" dump badging "$apk" | awk 'NR == 1')"
apk_name="$(sed -n "s/.*versionName='\([^']*\)'.*/\1/p" <<<"$badging")"
apk_code="$(sed -n "s/.*versionCode='\([^']*\)'.*/\1/p" <<<"$badging")"

echo "== Release files"
(cd "$root/echo_dashboard" &&
  go run ./cmd/echo-release manifest "${key_args[@]}" -version "$version" -program "$out/buddyplan-echo" \
    -apk "$apk" -apk-version-name "$apk_name" -apk-version-code "$apk_code" -out "$out/release" &&
  go run ./cmd/echo-release pack "${key_args[@]}" -version "$version" -program "$out/buddyplan-echo" \
    -out "$out/buddyplan-echo-$version.zip")

if [[ "$upload" == "--upload" ]]; then
  echo "== Upload to the GitHub Release v$version"
  gh release upload "v$version" "$out"/release/* --clobber
fi

echo "Release files in $out/release; Echo zip for the upgrades page: $out/buddyplan-echo-$version.zip"
