#!/usr/bin/env bash
# Submit one generated job and wait for a short while. Prints names and states only:
# workflow logs of a public repository are public.
set -euo pipefail

definition=$1 name=$2 resource_group=$3 workspace=$4
wait_minutes=${WAIT_MINUTES:-45}
scope=(--resource-group "$resource_group" --workspace-name "$workspace")

az ml job create --file "$definition" --name "$name" "${scope[@]}" --query name --output tsv --only-show-errors
echo "Submitted $name to $workspace"

deadline=$((SECONDS + wait_minutes * 60))
errors=0
while ((SECONDS < deadline)); do
  sleep 30
  if ! status=$(az ml job show --name "$name" "${scope[@]}" --query status --output tsv --only-show-errors); then
    errors=$((errors + 1))
    ((errors < 5)) || { echo "::error::Could not read the state of $name"; exit 1; }
    continue
  fi
  errors=0
  case $status in
    Completed) echo "$name completed"; exit 0 ;;
    Failed | Canceled | NotResponding)
      echo "::error::$name ended with status $status. Open it in Azure ML studio for the reason."
      exit 1
      ;;
  esac
done
# The workflow credential cannot be renewed for hours. A bundle is registered only when every
# gate passes, and Azure Monitor reports a failed run, so nothing is lost by leaving here.
echo "::notice::$name is still $status. Follow it in Azure ML studio; a failure raises an alert."
