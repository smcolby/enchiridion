#!/usr/bin/env bash
# Thin wrapper around the Zenodo REST API for depositing a folder of files
# (Markdown plus images) as a Zenodo deposition.
#
# Requires ZENODO_TOKEN in the environment. The token does not enter argv, so
# it does not appear in process listings; requests go through a curl config on
# stdin. Responses are written into a private 0700 temp directory removed on exit.
#
# Usage:
#   zenodo_api.sh verify
#       Confirm the token works and report production or sandbox. Run first.
#   zenodo_api.sh create
#       Create an empty draft. Prints id=, bucket=, draft_url=.
#   zenodo_api.sh upload <bucket_url> <dir>
#       Upload every regular file directly inside <dir> (non-recursive),
#       uploading Markdown files first. Note that Zenodo previews the first
#       previewable file in alphanumeric order unless the Preview checkbox is
#       ticked on the draft's Files section.
#   zenodo_api.sh newversion <deposition_id>
#       Create a new version of a published deposition (files copied).
#   zenodo_api.sh files <deposition_id>
#       List the deposition's files as "id filename".
#   zenodo_api.sh delete <deposition_id> <file_id>
#       Remove one file from the deposition.
#   zenodo_api.sh metadata <deposition_id> <metadata.json>
#       PUT metadata onto the draft (top-level "metadata" key required).
#   zenodo_api.sh publish <deposition_id>
#       Publish. Permanent and public: the DOI is minted and the record cannot
#       be deleted, only superseded by a new version. Confirm with user first.
#   zenodo_api.sh full <dir> <metadata.json> [--publish]
#       Create, upload, metadata; publish only with --publish, otherwise
#       print the draft review URL and stop.
#
# Production API by default; configure ZENODO_API_BASE=https://sandbox.zenodo.org/api
# for sandbox testing.

set -euo pipefail

API_BASE="${ZENODO_API_BASE:-https://zenodo.org/api}"
OUT=$(mktemp -d)
chmod 700 "$OUT"
trap 'rm -rf "$OUT"' EXIT

die() { echo "error: $*" >&2; exit 1; }

need_token() {
  [ -n "${ZENODO_TOKEN:-}" ] || die "ZENODO_TOKEN is not set"
}

# Escape backslashes and double quotes for curl -K config syntax
curl_escape() {
  local s="$1"
  s="${s//\\/\\\\}"
  s="${s//\"/\\\"}"
  printf '%s' "$s"
}

# URL-encode a single path segment (filename) for Zenodo bucket PUT requests
url_encode() {
  python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""), end="")' "$1"
}

# Send one request through a curl config on stdin so the token stays out of argv
req() {
  local url="$1" out="$2" method="${3:-}" payload="${4:-}"
  local esc_url esc_out esc_payload
  esc_url=$(curl_escape "${url}?access_token=${ZENODO_TOKEN}")
  esc_out=$(curl_escape "$out")
  {
    printf 'url = "%s"\n' "$esc_url"
    printf 'output = "%s"\n' "$esc_out"
    printf 'silent\n'
    printf 'show-error\n'
    printf 'write-out = "%%{http_code}"\n'
    if [ -n "$method" ]; then
      printf 'request = "%s"\n' "$method"
      if [ -n "$payload" ]; then
        if [ "${payload#@}" != "$payload" ]; then
          # File uploads use curl's default application/octet-stream content type
          esc_payload=$(curl_escape "${payload#@}")
          printf 'upload-file = "%s"\n' "$esc_payload"
        else
          esc_payload=$(curl_escape "$payload")
          printf 'header = "Content-Type: application/json"\n'
          printf 'data = "@%s"\n' "$esc_payload"
        fi
      elif [ "$method" != "POST" ]; then
        printf 'header = "Content-Type: application/json"\n'
      fi
    fi
  } | curl -K -
}

cmd_verify() {
  need_token
  local status
  status=$(req "${API_BASE}/deposit/depositions" "$OUT/verify.json")
  if [ "$status" = "200" ]; then
    echo "OK: token is valid for ${API_BASE}"
    if [[ "$API_BASE" == *sandbox* ]]; then
      echo "NOTE: this is the SANDBOX API, publishing here does not create a real public record."
    else
      echo "NOTE: this is the PRODUCTION API, publishing here is permanent and public."
    fi
  else
    die "token check failed against ${API_BASE} (HTTP $status). Wrong token, or wrong instance (try ZENODO_API_BASE=https://sandbox.zenodo.org/api)."
  fi
}

cmd_create() {
  need_token
  local status
  echo '{}' > "$OUT/empty.json"
  status=$(req "${API_BASE}/deposit/depositions" "$OUT/create.json" POST "$OUT/empty.json")
  [ "$status" = "201" ] || die "create failed (HTTP $status): $(cat "$OUT/create.json")"
  python3 - "$OUT/create.json" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as fh:
    d = json.load(fh)
print("id=" + str(d["id"]))
print("bucket=" + d["links"]["bucket"])
print("draft_url=" + d["links"]["html"])
PY
}

cmd_upload() {
  need_token
  [ $# -ge 2 ] || die "usage: $0 upload <bucket_url> <dir>"
  local bucket="$1" dir="$2"
  [ -d "$dir" ] || die "not a directory: $dir"
  local f base encoded status seen=$'\n'
  # Upload Markdown files first, then remaining assets; newline-delimited tracking handles spaces safely
  for f in "$dir"/*.md "$dir"/*; do
    [ -f "$f" ] || continue
    case "$seen" in *$'\n'"$f"$'\n'*) continue ;; esac
    seen="${seen}${f}"$'\n'
    base=$(basename "$f")
    encoded=$(url_encode "$base")
    echo "uploading $base ..." >&2
    status=$(req "${bucket}/${encoded}" "$OUT/upload_resp.json" PUT "@$f")
    [ "$status" = "201" ] || die "upload of $base failed (HTTP $status): $(cat "$OUT/upload_resp.json")"
  done
  echo "all files in $dir uploaded" >&2
}

cmd_newversion() {
  need_token
  [ $# -ge 1 ] || die "usage: $0 newversion <deposition_id>"
  local dep_id="$1" status
  echo '{}' > "$OUT/empty.json"
  status=$(req "${API_BASE}/deposit/depositions/${dep_id}/actions/newversion" "$OUT/newversion.json" POST "$OUT/empty.json")
  [ "$status" = "201" ] || die "new version failed (HTTP $status): $(cat "$OUT/newversion.json")"
  python3 - "$OUT/newversion.json" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as fh:
    d = json.load(fh)
print("id=" + str(d["id"]))
print("bucket=" + d["links"]["bucket"])
print("draft_url=" + d["links"]["html"])
PY
}

cmd_files() {
  need_token
  [ $# -ge 1 ] || die "usage: $0 files <deposition_id>"
  local dep_id="$1" status
  status=$(req "${API_BASE}/deposit/depositions/${dep_id}/files" "$OUT/files.json")
  [ "$status" = "200" ] || die "file listing failed (HTTP $status)"
  python3 - "$OUT/files.json" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as fh:
    d = json.load(fh)
for f in d:
    print(f["id"], f["filename"])
PY
}

cmd_delete() {
  need_token
  [ $# -ge 2 ] || die "usage: $0 delete <deposition_id> <file_id>"
  local dep_id="$1" file_id="$2" status
  status=$(req "${API_BASE}/deposit/depositions/${dep_id}/files/${file_id}" "$OUT/delete_resp.json" DELETE)
  [ "$status" = "204" ] || die "delete failed (HTTP $status): $(cat "$OUT/delete_resp.json")"
}

cmd_metadata() {
  need_token
  [ $# -ge 2 ] || die "usage: $0 metadata <deposition_id> <metadata.json>"
  local dep_id="$1" meta_file="$2" status
  [ -f "$meta_file" ] || die "no such file: $meta_file"
  status=$(req "${API_BASE}/deposit/depositions/${dep_id}" "$OUT/metadata_resp.json" PUT "$meta_file")
  [ "$status" = "200" ] || die "metadata update failed (HTTP $status): $(cat "$OUT/metadata_resp.json")"
  python3 - "$OUT/metadata_resp.json" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as fh:
    d = json.load(fh)
doi = d.get("metadata", {}).get("prereserve_doi", {}).get("doi", "(none)")
print("prereserved_doi=" + doi)
print("draft_url=" + d["links"]["html"])
PY
}

cmd_publish() {
  need_token
  [ $# -ge 1 ] || die "usage: $0 publish <deposition_id>"
  local dep_id="$1" status
  echo '{}' > "$OUT/empty.json"
  status=$(req "${API_BASE}/deposit/depositions/${dep_id}/actions/publish" "$OUT/publish_resp.json" POST "$OUT/empty.json")
  [ "$status" = "202" ] || die "publish failed (HTTP $status): $(cat "$OUT/publish_resp.json")"
  python3 - "$OUT/publish_resp.json" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as fh:
    d = json.load(fh)
print("doi=" + d["doi"])
if d.get("conceptdoi"):
    print("concept_doi=" + d["conceptdoi"])
print("record_url=" + d["links"]["record_html"])
PY
}

cmd_full() {
  need_token
  [ $# -ge 2 ] || die "usage: $0 full <dir> <metadata.json> [--publish]"
  local dir="$1" meta_file="$2" do_publish="${3:-}"
  local create_out id bucket
  create_out=$(cmd_create)
  id=$(echo "$create_out" | sed -n 's/^id=//p')
  bucket=$(echo "$create_out" | sed -n 's/^bucket=//p')
  echo "$create_out"
  cmd_upload "$bucket" "$dir"
  cmd_metadata "$id" "$meta_file"
  if [ "$do_publish" = "--publish" ]; then
    cmd_publish "$id"
  else
    echo "draft staged, NOT published. Review at the draft_url above, then run:" >&2
    echo "  $0 publish $id" >&2
  fi
}

main() {
  local sub="${1:-}"; shift || true
  case "$sub" in
    verify)     cmd_verify "$@" ;;
    create)     cmd_create "$@" ;;
    upload)     cmd_upload "$@" ;;
    metadata)   cmd_metadata "$@" ;;
    publish)    cmd_publish "$@" ;;
    newversion) cmd_newversion "$@" ;;
    files)      cmd_files "$@" ;;
    delete)     cmd_delete "$@" ;;
    full)       cmd_full "$@" ;;
    *) die "usage: $0 {verify|create|upload|metadata|publish|newversion|files|delete|full} ..." ;;
  esac
}

main "$@"
