#!/usr/bin/env bash
# Writes PROTOCOL.md from the TECHO5 OS repository's docs/app-screen-protocol.md, pinned in PROTOCOL.ref.
#
#   tools/sync_protocol.sh <tag|commit>   take the protocol at that ref, and pin it
#   tools/sync_protocol.sh                write it again at the pinned ref
#   tools/sync_protocol.sh --check        fail when PROTOCOL.md is not the pinned ref's (CI)
#
# Needs only git and curl: techo5 is public, so no login is needed.
set -euo pipefail
cd "$(dirname "$0")/.."

repo=dennisyakkz/techo5
src=docs/app-screen-protocol.md

check=0
if [[ "${1:-}" == --check ]]; then
	check=1
	shift
fi

if [[ $# -gt 0 ]]; then
	ref=$1
else
	read -r ref _ <PROTOCOL.ref
fi

# A tag or branch becomes the commit it names (peeled for an annotated tag); a full commit stays.
if [[ $ref =~ ^[0-9a-f]{40}$ ]]; then
	sha=$ref
	label=$(awk 'NR==1 && $1=="'"$ref"'" {print $2}' PROTOCOL.ref 2>/dev/null || true)
	label=${label:-$ref}
else
	sha=$(git ls-remote "https://github.com/$repo" "refs/tags/$ref^{}" "refs/tags/$ref" "refs/heads/$ref" |
		sort -k2 -r | awk 'NR==1 {print $1}')
	if [[ -z $sha ]]; then
		echo "sync_protocol: no tag or branch '$ref' in $repo" >&2
		exit 1
	fi
	label=$ref
fi

body=$(curl -fsSL "https://raw.githubusercontent.com/$repo/$sha/$src")
version=$(sed -n 's/^\*\*Protocol version \([0-9]\+\)\.\*\*.*$/\1/p' <<<"$body" | head -n1)
if [[ -z $version ]]; then
	echo "sync_protocol: no '**Protocol version N.**' line in $src at $sha" >&2
	exit 1
fi

render() {
	cat <<EOF
<!--
A COPY, written by tools/sync_protocol.sh: never edit it by hand. The original is $src in
github.com/$repo (the TECHO5 OS fork), here at $label ($sha), protocol version $version.
Ask for changes in the private github.com/dennisyakkz/buddyplan-techo5-requests; once one is in a
techo5 tag, run tools/sync_protocol.sh <tag>. Paths below such as echod/... are in that repository.
-->

EOF
	printf '%s\n' "$body"
}

if [[ $check == 1 ]]; then
	if ! diff -u PROTOCOL.md <(render) >&2; then
		echo "sync_protocol: PROTOCOL.md is not techo5's $src at $label. Run tools/sync_protocol.sh; never edit PROTOCOL.md by hand." >&2
		exit 1
	fi
	echo "PROTOCOL.md is techo5 $label, protocol version $version."
	exit 0
fi

render >PROTOCOL.md.part
mv PROTOCOL.md.part PROTOCOL.md
echo "$sha $label" >PROTOCOL.ref.part
mv PROTOCOL.ref.part PROTOCOL.ref
echo "PROTOCOL.md is now techo5 $label ($sha), protocol version $version."
echo "Check the diff, then adapt internal/host, the code and the REQ-ECH- requirements that depend on it."
