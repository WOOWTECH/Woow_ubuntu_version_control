#!/usr/bin/env bash
# Render the Headscale package's optional ngrok unit with the package's own renderer, for woow-release.py
# components (headscale-ngrok), which installs it account-gated and never starts it.
#
#   render-headscale-ngrok.sh <package checkout> <settings file> <work folder>
#
# The package's scripts/install.sh renders quadlet/optional/headscale-ngrok.container only when ngrok is enabled
# and the device's own ngrok token is a Podman secret, and then starts it; an image has neither. This script
# runs the same steps as install.sh's render stage on that template alone: quadlet-lib's ql_env_load and
# ql_render with the package's render-vars, and render_args (scripts/render-args.sh) from the settings file,
# which computes HEADSCALE_NGROK_EXEC. Output: <work folder>/out/headscale-ngrok.container. Nothing else is
# read or written; no unit is installed, no container is created.
set -euo pipefail
repo=${1:?usage: render-headscale-ngrok.sh <package checkout> <settings file> <work folder>}
settings=${2:?usage: render-headscale-ngrok.sh <package checkout> <settings file> <work folder>}
work=${3:?usage: render-headscale-ngrok.sh <package checkout> <settings file> <work folder>}
[[ -f $repo/quadlet/optional/headscale-ngrok.container ]] || { echo "no optional ngrok unit in $repo" >&2; exit 2; }
[[ -f $settings ]] || { echo "no settings file $settings" >&2; exit 2; }
# shellcheck source=/dev/null
. "$repo/scripts/lib/quadlet-lib.sh"
# shellcheck source=/dev/null
. "$repo/scripts/render-args.sh"
# The package's example settings are 0644; the device's own file is 0600. Both render the same way.
export QL_ENV_MODE_CHECK=0
mkdir -p "$work/src" "$work/out"
cp -p "$repo/quadlet/optional/headscale-ngrok.container" "$work/src/"
RENDER_ARGS=()
ql_env_load "$settings"
render_args "$settings"
ql_render "$work/src" "$settings" "$repo/quadlet/render-vars" "$work/out" "${RENDER_ARGS[@]}"
