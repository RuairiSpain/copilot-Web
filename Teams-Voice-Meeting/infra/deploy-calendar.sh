#!/usr/bin/env bash
# Calendar mode deploy: the agent reads its Outlook calendar through Microsoft Graph and joins its Teams
# meetings. Separate from deploy.sh invite mode: no Foundry, ACS, VNet or phone number involved.
#
#   ./deploy.sh --mode calendar --name tvm --agent-mailbox agent@contoso.com --callback-url https://bot.contoso.com/api/calling
#
# You host the notification receiver yourself (`teams-voice calendar run`, port 8080) behind that public HTTPS URL.
# Needs: az (logged in), permission to create Entra apps and grant admin consent, python3 3.10+.
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(cd .. && pwd)"

NAME=tvm LOCATION=westeurope SUBSCRIPTION="" MAILBOX="" CALLBACK="" GRANT_CONSENT=false ENTRA_CAL=false ROTATE=false
while [[ $# -gt 0 ]]; do
  case "$1" in
    --mode) shift 2 ;;
    --name) NAME="$2"; shift 2 ;;
    --location) LOCATION="$2"; shift 2 ;;
    --subscription) SUBSCRIPTION="$2"; shift 2 ;;
    --agent-mailbox) MAILBOX="$2"; shift 2 ;;
    --callback-url) CALLBACK="$2"; shift 2 ;;
    --grant-consent) GRANT_CONSENT=true; shift ;;
    --entra-calendar-read) ENTRA_CAL=true; shift ;;
    --rotate-secret) ROTATE=true; shift ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; exit 2 ;;
  esac
done
[[ -n "$MAILBOX" && -n "$CALLBACK" ]] || { echo "--agent-mailbox and --callback-url are required" >&2; exit 2; }
[[ "$ENTRA_CAL" == true && "$GRANT_CONSENT" == true ]] && {
  echo "--entra-calendar-read and --grant-consent cannot be combined: consent for Calendars.Read is tenant-wide until an" >&2
  echo "application access policy limits it to $MAILBOX. Deploy first, create the policy, then grant consent separately." >&2
  exit 2
}
[[ "$CALLBACK" == https://* ]] || { echo "--callback-url must be https://" >&2; exit 2; }

log()  { printf '\n==> %s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
command -v az >/dev/null || { echo "Azure CLI (az) is required" >&2; exit 1; }

[[ -n "$SUBSCRIPTION" ]] && az account set --subscription "$SUBSCRIPTION"
az account show >/dev/null 2>&1 || az login >/dev/null
TENANT_ID="$(az account show --query tenantId -o tsv)"
RG="rg-$NAME-cal"
GRAPH_APP=00000003-0000-0000-c000-000000000000

log "Resource providers and resource group"
az provider register --namespace Microsoft.BotService --wait >/dev/null
az group create --name "$RG" --location "$LOCATION" >/dev/null

log "Entra app registration (single tenant)"
APP_NAME="$NAME-teams-voice-calendar"
APP_ID="$(az ad app list --filter "displayName eq '$APP_NAME'" --query "[0].appId" -o tsv)"
if [[ -z "$APP_ID" ]]; then
  APP_ID="$(az ad app create --display-name "$APP_NAME" --sign-in-audience AzureADMyOrg --query appId -o tsv)"
  az ad sp create --id "$APP_ID" >/dev/null
fi

log "Graph application permissions"
role_id() { az ad sp show --id "$GRAPH_APP" --query "appRoles[?value=='$1' && contains(allowedMemberTypes,'Application')].id | [0]" -o tsv; }
JOIN_ROLE="$(role_id Calls.JoinGroupCall.All)"
[[ -n "$JOIN_ROLE" ]] || { echo "Could not find the Graph app role Calls.JoinGroupCall.All; check you can read service principals" >&2; exit 1; }
PERMS=("$JOIN_ROLE=Role")
SP_OID="$(az ad sp show --id "$APP_ID" --query id -o tsv)"
CAL_ROLE="$(role_id Calendars.Read)"
if [[ "$ENTRA_CAL" != true && -n "$CAL_ROLE" ]]; then
  # `az ad app permission add` keeps what is already requested, so an app made earlier with --entra-calendar-read
  # still asks for (and may hold) tenant-wide calendar read. Refuse to treat it as mailbox-scoped.
  GRANTED="$(az rest --method get --url "https://graph.microsoft.com/v1.0/servicePrincipals/$SP_OID/appRoleAssignments" \
             --query "value[?appRoleId=='$CAL_ROLE'].id | [0]" -o tsv 2>/dev/null || true)"
  if [[ -n "$GRANTED" ]]; then
    echo "This app already holds a tenant-wide Calendars.Read grant, which makes mailbox-scoped RBAC meaningless." >&2
    echo "Revoke it, then re-run:  az rest --method delete --url https://graph.microsoft.com/v1.0/servicePrincipals/$SP_OID/appRoleAssignments/$GRANTED" >&2
    exit 1
  fi
  az ad app permission delete --id "$APP_ID" --api "$GRAPH_APP" --api-permissions "$CAL_ROLE" >/dev/null 2>&1 || true  # drop a leftover request
fi
# Calendar read. Exchange RBAC for Applications is ADDITIVE with Entra consent, so an Entra Calendars.Read grant
# would make every mailbox readable whatever RBAC scope you set. The default therefore requests no Entra calendar
# permission: an Exchange admin grants calendar read on the agent mailbox only, through RBAC for Applications.
# --entra-calendar-read requests Calendars.Read instead (the application access policy route, tenant-wide until
# such a policy exists).
if [[ "$ENTRA_CAL" == true ]]; then
  [[ -n "$CAL_ROLE" ]] || { echo "Could not find the Graph app role Calendars.Read" >&2; exit 1; }
  PERMS+=("$CAL_ROLE=Role")
fi
az ad app permission add --id "$APP_ID" --api "$GRAPH_APP" --api-permissions "${PERMS[@]}" >/dev/null
CONSENT_URL="https://login.microsoftonline.com/$TENANT_ID/adminconsent?client_id=$APP_ID"
# Consent is not granted unless you pass --grant-consent.
if [[ "$GRANT_CONSENT" == true ]]; then
  az ad app permission admin-consent --id "$APP_ID" >/dev/null 2>&1 || warn "Admin consent failed. A tenant admin can grant it: $CONSENT_URL"
fi

log "Azure Bot with the Teams calling webhook set to $CALLBACK"
az deployment group create --resource-group "$RG" --name teams-voice-calendar --template-file calendar.bicep \
  --parameters prefix="$NAME" botAppId="$APP_ID" callbackUrl="$CALLBACK" >/dev/null

ENV_FILE="$ROOT/.env.calendar"
# Reuse a saved secret only if it belongs to THIS app and tenant, is under 300 days old (secrets last a year), and
# --rotate-secret was not given.
SECRET="" CREATED_AT=""
if [[ -f "$ENV_FILE" && "$ROTATE" != true ]]; then
  SAVED="$( . "$ENV_FILE" 2>/dev/null
            [[ "${AZURE_CLIENT_ID:-}" == "$APP_ID" && "${AZURE_TENANT_ID:-}" == "$TENANT_ID" ]] || exit 0
            age=$(( $(date +%s) - ${AZURE_CLIENT_SECRET_CREATED:-0} ))
            (( age >= 0 && age < 300 * 86400 )) || exit 0
            printf '%s\n%s' "${AZURE_CLIENT_SECRET_CREATED:-}" "${AZURE_CLIENT_SECRET:-}" )"
  CREATED_AT="${SAVED%%$'\n'*}"; SECRET="${SAVED#*$'\n'}"
  [[ -n "$SAVED" ]] || { CREATED_AT=""; SECRET=""; }
fi
if [[ -z "$SECRET" ]]; then
  log "Creating a client secret (stored only in $ENV_FILE)"
  SECRET="$(az ad app credential reset --id "$APP_ID" --append --display-name teams-voice-calendar --years 1 --query password -o tsv)"
  CREATED_AT="$(date +%s)"
fi
# The file is sourced by a shell, so every value is shell-quoted (a callback URL with '&' would otherwise break it).
# Make it owner-only BEFORE the secret goes in: umask does not change the mode of a file that already exists.
( umask 077; : > "$ENV_FILE" )
chmod 600 "$ENV_FILE"
{
  printf 'JOIN_MODE=%q\n' calendar
  printf 'AGENT_MAILBOX=%q\n' "$MAILBOX"
  printf 'CALLBACK_URL=%q\n' "$CALLBACK"
  printf 'GRAPH_TENANT_ID=%q\n' "$TENANT_ID"
  printf 'AZURE_TENANT_ID=%q\n' "$TENANT_ID"
  printf 'AZURE_CLIENT_ID=%q\n' "$APP_ID"
  printf 'AZURE_CLIENT_SECRET=%q\n' "$SECRET"
  printf 'AZURE_CLIENT_SECRET_CREATED=%q\n' "$CREATED_AT"
} > "$ENV_FILE"

log "Python CLI"
[[ -d "$ROOT/.venv" ]] || python3 -m venv "$ROOT/.venv"
"$ROOT/.venv/bin/python" -m pip install -q -e "$ROOT"

log "Done. Remaining manual steps"
cat <<EOT
  1. Exchange admin, BEFORE any consent: give the app read access to the agent mailbox ONLY, using Exchange RBAC for
     Applications (https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac), and make the
     mailbox accept invites automatically:
       Set-CalendarProcessing -Identity $MAILBOX -AutomateProcessing AutoAccept
     Do not also grant Entra Calendars.Read: it is additive and would expose every mailbox.
     (If you used --entra-calendar-read, create an application access policy for $MAILBOX first.)
  2. A tenant admin grants consent for Calls.JoinGroupCall.All (or re-run with --grant-consent): $CONSENT_URL
  3. Host the receiver at $CALLBACK:
       set -a; . $ENV_FILE; set +a; $ROOT/.venv/bin/teams-voice run
  4. Test: $ROOT/.venv/bin/teams-voice calendar list   then invite $MAILBOX to a Teams meeting.
  Limit: the agent joins the meeting but has no live audio to a voice agent yet (see README).
EOT
