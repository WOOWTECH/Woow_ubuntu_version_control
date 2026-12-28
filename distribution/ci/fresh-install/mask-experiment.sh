#!/usr/bin/env bash
# CI only (throwaway runner): harness self-test of the credential masking in collect.sh, with real
# podman secrets of the multi-line shapes the packages create: the EMQX bootstrap CSV (header line
# plus user line), the code-server config.yaml and an odoo.conf, plus a connection string under a
# plain key (db_uri = postgres://user:password@host/db), a one-line JSON secret whose URL holds a
# token query parameter and one whose URL (with another token) is JSON inside a JSON string
# (backslash-escaped quotes), an env file (with a database URL under a plain key) and a container whose
# log prints the secrets, the URL password in another URL and alone, and each token as "token=...".
# Run 52105140803 printed the second and later lines of such secrets in clear; this checks that it
# cannot happen again. Unlike the experiments, it is a check: the job fails when a masking
# check fails.
#
#   mask-experiment.sh
#
# 1. Generate throwaway values and mask them (one ::add-mask:: per value) before any use.
# 2. Create the secrets, the env file and the printing container.
# 3. Run collect.sh exactly as the workflow does, with its own RUNNER_TEMP and its console output
#    captured in a private file (never printed, never uploaded); then once more with a file scrub
#    that fails (a python3 wrapper makes "credentials.py scrub" exit 3), over a package log that
#    holds a value.
# 4. mask-check.py: collect.sh exited 0; its console shows only single-line mask commands before
#    the "masked N" line; every line of every secret and every generated value (the two URL
#    passwords and the JSON secrets' tokens included) has its own mask; the scrubbed logs hold none
#    of them; the guard stops the output of the masking code before 666b035 (negative control); and
#    with the failing scrub collect.sh failed for that reason (the guard passed and printed its
#    "masked N" line, then collect.sh printed its scrub failure message), printed no log and left no
#    log for the upload. Counts only, never values.
# The workflow's own collect step then runs collect.sh again on the same secrets; after the run,
# public-logs.sh, run by hand, checks that this public log shows nothing before its "masked N" line.
set -euo pipefail
shopt -s inherit_errexit
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd "$HERE/../../.." && pwd)
LOCK=$ROOT/distribution/releases/2026.12.27-rc1/lock.json
OUT=${RUNNER_TEMP:?}/fresh-out
WORK=$RUNNER_TEMP/mask-check # generated values and the inner collect run: private, never uploaded
mkdir -p "$OUT/logs" "$WORK/expected" "$WORK/inner"
chmod 700 "$WORK"

# ---- 1. throwaway values, masked before any use -------------------------------------------------
for name in mqtt code db admin env url urlenv urlquery urlescaped; do
  value=$(python3 -I -c 'import secrets; print(secrets.token_urlsafe(24))')
  echo "::add-mask::$value"
  printf '%s' "$value" >"$WORK/expected/value-$name"
done
value() { cat "$WORK/expected/value-$1"; }

# ---- 2. secrets in the packages' shapes, an env file, a container that prints the secrets --------
printf 'user_id,password,is_superuser\nfresh-mqtt,%s,false' "$(value mqtt)" >"$WORK/expected/secret-emqx-bootstrap"
printf 'auth: password\npassword: "%s"\ncert: false' "$(value code)" >"$WORK/expected/secret-code-server-config"
printf '[options]\ndb_host = fresh-postgres\ndb_port = 5432\ndb_user = odoo\ndb_password = %s\nadmin_passwd = %s\nproxy_mode = True\nlist_db = False\n' \
  "$(value db)" "$(value admin)" >"$WORK/expected/secret-odoo-conf"
printf 'db_uri = postgres://fresh-app:%s@fresh-db:5432/app' "$(value url)" >"$WORK/expected/secret-db-uri"
printf '{"name":"fresh-api","url":"https://fresh-api.example/v1/hook?mode=ro&token=%s"}' "$(value urlquery)" \
  >"$WORK/expected/secret-json-url"
printf '{"name":"fresh-api","config":"{\\"url\\":\\"https://fresh-api.example/v1/hook?mode=ro&token=%s\\"}"}' \
  "$(value urlescaped)" >"$WORK/expected/secret-json-escaped"
for name in emqx-bootstrap code-server-config odoo-conf db-uri json-url json-escaped; do
  podman secret create "fresh-mask-$name" "$WORK/expected/secret-$name" >/dev/null
done
mkdir -p "$HOME/.config/fresh-mask"
printf 'FRESH_PORT=18000\nFRESH_ADMIN_PASSWORD=%s\nFRESH_DATABASE_URL=postgresql://fresh:%s@fresh-db/app\n' \
  "$(value env)" "$(value urlenv)" >"$HOME/.config/fresh-mask/fresh-mask.env"
chmod 600 "$HOME/.config/fresh-mask/fresh-mask.env"
read -r reference ident < <(python3 -I -c '
import json, sys
lock = json.load(open(sys.argv[1]))
ident = lock["containers"]["woow-mcp-edge"]["image_id"]
record = lock["images"][ident]
assert not record["private_material"]
print(record["reference"], ident)' "$LOCK")
got=$(podman pull -q --arch=amd64 "$reference" | tail -n1)
[[ ${got#sha256:} == "$ident" ]] || { echo "pulled ${got:0:19}, the lock records ${ident:0:12}" >&2; exit 1; }
echo "printer image: $reference (${ident:0:12}, matches the lock)"
podman run --name fresh-mask-printer --user 0:0 --entrypoint /bin/sh \
  --secret fresh-mask-emqx-bootstrap --secret fresh-mask-code-server-config --secret fresh-mask-odoo-conf \
  --secret fresh-mask-db-uri --secret fresh-mask-json-url --secret fresh-mask-json-escaped "$reference" \
  -c 'for f in /run/secrets/fresh-mask-*; do cat "$f"; echo; done
uri=$(cat /run/secrets/fresh-mask-db-uri); pw=${uri#*://*:}; pw=${pw%%@*}
echo "connecting to postgresql://other:$pw@elsewhere:5432/app?sslmode=disable"; echo "retrying with $pw"
hook=$(cat /run/secrets/fresh-mask-json-url); tok=${hook##*token=}; tok=${tok%%\"*}
echo "calling the hook with token=$tok"
esc=$(cat /run/secrets/fresh-mask-json-escaped); etok=${esc##*token=}; etok=${etok%%\\*}
echo "calling the escaped hook with token=$etok"' >/dev/null
echo "secrets: $(podman secret ls --format '{{.Name}}' | grep -c '^fresh-mask-'); printer exited with $(podman container inspect --format '{{.State.ExitCode}}' fresh-mask-printer)"

# ---- 3. collect.sh as the workflow runs it, console captured --------------------------------------
# A package log (no journal or container log: the token rule does not apply) with both URL passwords
# and the JSON secrets' tokens.
mkdir -p "$WORK/inner/fresh-out/logs"
printf 'install printed postgresql://other:%s@elsewhere/app and %s, then token=%s and token=%s\n' "$(value url)" \
  "$(value urlenv)" "$(value urlquery)" "$(value urlescaped)" >"$WORK/inner/fresh-out/logs/install.log"
if RUNNER_TEMP=$WORK/inner bash "$HERE/collect.sh" experiment-mask-inner >"$WORK/console.txt" 2>&1; then
  inner=0
else
  inner=$?
fi
# The same with a file scrub that fails, over a package log that holds a value.
mkdir -p "$WORK/broken-bin" "$WORK/inner-broken/fresh-out/logs"
printf '#!/usr/bin/env bash\nfor a in "$@"; do [[ $a == scrub ]] && exit 3; done\nexec %s "$@"\n' \
  "$(command -v python3)" >"$WORK/broken-bin/python3"
chmod +x "$WORK/broken-bin/python3"
printf 'install printed %s\n' "$(value db)" >"$WORK/inner-broken/fresh-out/logs/install.log"
if PATH=$WORK/broken-bin:$PATH RUNNER_TEMP=$WORK/inner-broken bash "$HERE/collect.sh" experiment-mask-broken \
  >"$WORK/console-broken.txt" 2>&1; then
  broken=0
else
  broken=$?
fi

# ---- 4. checks -------------------------------------------------------------------------------------
python3 -I "$HERE/mask-check.py" "$WORK" "$inner" "$OUT/mask-check.json" "$HOME/.config" "$broken" \
  | tee "$OUT/logs/mask-check.log"
