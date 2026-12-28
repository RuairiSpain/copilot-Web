# Teams-Voice-Meeting

An Azure AI Foundry **voice agent** that answers calls to a Microsoft Teams Phone number, through Teams Phone
extensibility and Azure Communication Services (ACS). Add the number to a Teams meeting as a phone participant
(or dial it) and the agent joins the call, listens and speaks.

Foundry owns the call. It answers through ACS, runs speech recognition and synthesis, and handles turn taking
and interruptions. There is **no runtime service to host**. This repo provides:

* `infra/deploy.sh` and `infra/main.bicep`: one script that deploys the whole estate.
* `teams-voice`: a small CLI (`azure-ai-projects` 2.10.x, pinned) that creates the voice agent and Teams telephony
  binding, and lists, watches and ends calls.

```
Teams meeting / caller --> Teams Phone number (resource account) --> ACS --IncomingCall--> Event Grid
        --> Foundry binding (incoming_call_url) --> voice agent (media over ACS)
```

## Two join modes (switch with `JOIN_MODE`)

| | `invite` (default) | `calendar` |
| --- | --- | --- |
| How the agent gets into a meeting | A participant adds the agent's phone number to the call | The agent is on the invite; it reads its own Outlook calendar and joins at start time |
| Path | Teams Phone number, ACS, Foundry telephony binding | Microsoft Graph: calendar read, then `POST /communications/calls` |
| Voice agent speaks | Yes, Foundry handles the audio | **Not yet.** See "Calendar mode limit" |
| Network | Foundry private endpoint, no public endpoint of yours | One public HTTPS endpoint of yours for Graph call notifications |
| Deploy | `infra/deploy.sh` | `infra/deploy.sh --mode calendar` |
| Code | `foundry.py`, `consent.py`, `config.py` | `calendar_join/` |

The two modes share no code. A test checks that neither imports the other; only `cli.py` knows about both.
`teams-voice run` starts whichever mode `JOIN_MODE` names.

## Calendar mode

```bash
infra/deploy.sh --mode calendar --name tvm --agent-mailbox agent@contoso.com \
    --callback-url https://bot.contoso.com/api/calling
```

This creates an Entra app that requests the Graph application permission `Calls.JoinGroupCall.All`, an Azure Bot whose
calling webhook is your callback URL, and `.env.calendar` (holds a client secret, git-ignored; it is reused only when its
app and tenant IDs match the deployment). You host `teams-voice run` behind the callback URL; it listens on port 8080 and
refuses to start without `CALLBACK_URL`.

**Reading the agent's calendar, and why it is not an Entra permission by default.** An Entra `Calendars.Read` application
grant can read every mailbox in the tenant, and Exchange RBAC for Applications is additive with it, so granting both
leaves the RBAC scope with no effect. The script therefore requests **no** calendar permission from Entra unless you pass
`--entra-calendar-read`. The default route: an Exchange admin grants calendar read on the agent mailbox only, through
[RBAC for Applications](https://learn.microsoft.com/en-us/exchange/permissions-exo/application-rbac), and sets the mailbox to
auto-accept invites. With `--entra-calendar-read`, create an application access policy for the mailbox before anyone grants
consent. Consent is never granted unless you pass `--grant-consent`, and `--entra-calendar-read` cannot be combined with it:
grant calendar consent as a separate step once the policy exists. Default RBAC deployments stop if the app already
requests or holds any Graph calendar application permission. Explicitly remove the stale requests and grants
after reviewing their impact before reusing that app with mailbox-scoped RBAC. Permission inspection errors or
incomplete grant listings also stop deployment rather than assuming the app is scoped.
`.env.calendar` is created owner-only (mode 600) before the secret is written. A saved secret is reused only while it is
under 300 days old; `--rotate-secret` forces a new one.

**The scheduler skips meetings whose tenant cannot be verified as local** (anyone who can invite the mailbox could
otherwise send the agent into any meeting). It compares the tenant ID in long join URLs with `GRAPH_TENANT_ID`;
short `/meet/` URLs carry no tenant ID and are skipped too. Set `ALLOW_EXTERNAL_MEETINGS=true` to allow both external
and unverifiable meetings. This is a URL-based guard, not authenticated proof of organizer identity. The manual
`calendar join-url` command bypasses this scheduler guard.

What `teams-voice calendar run` does:

1. Every `POLL_SECONDS`, `GET /users/{agent}/calendarView` for events starting within `JOIN_LEAD_SECONDS`, or already running.
2. Keeps Teams meetings that are not cancelled and not declined.
3. Parses the join URL (long `meetup-join` or short `/meet/<id>?p=` form, the two forms the Microsoft EchoBot sample accepts)
   and posts a join request to Graph.
4. Confirms the call reached `established` (a call ID only means Graph accepted the request; a call that ends first is
   retried up to `MAX_JOIN_ATTEMPTS`), and sends Graph a `keepAlive` every 15 minutes, because Graph drops a call that has had
   no request for 45 minutes. Both continue when the calendar read fails.
5. Re-reads each joined meeting by event ID before call maintenance, including between long calendar polls, because the
   short discovery window cannot see it change: a cancelled, declined
   or deleted meeting is left at once; one postponed beyond the join lead is left and forgotten so it is joined at its new
   start; updated end times are honoured even while a failed leave is retried. A call that disappears after it was established is final (the organizer
   removed the agent), so it is not rejoined; retries are only for calls that never established.
6. Attempts to leave `LEAVE_AFTER_END_SECONDS` after the scheduled end; failed requests are retried on later ticks. A meeting
   is tracked by its calendar event ID, so rescheduling does not cause a second join, and an extended end time is picked up.
   Meetings skipped by the tenant guard are re-checked each poll, so changing the policy takes effect without clearing state.
   State is kept in `.calendar-state.json` (owner-only; a corrupt file stops the run instead of being treated as empty history) so a normal restart neither rejoins nor forgets to leave. A crash between a
   successful join and saving the state can still cause a duplicate join.

Other commands: `teams-voice calendar list` shows the meetings it sees; `teams-voice calendar join-url <url>` joins one now.

**Calendar mode limit.** The join uses Graph service-hosted media, so the agent appears in the meeting but has no live audio
stream to Foundry. Live audio needs application-hosted media: Microsoft's media SDK (.NET, and in the EchoBot sample
Windows with a public IP, ports and a certificate) bridging 16 kHz PCM audio to a voice model. That bridge is not built; see [docs/audio-bridge-scope.md](docs/audio-bridge-scope.md) for the options, effort and spikes.
Until it is, use calendar mode to prove the scheduling and join, or use `invite` mode for a working voice.

**Unverified in calendar mode:** the organizer-meeting join body (built the way the EchoBot sample does), whether the
callback must authenticate Graph's notifications (this MVP does not authenticate them and only logs them; the receiver bounds its memory, times out stalled clients and answers malformed payloads with 400, it caps concurrent connections at 32 and total request time at 30 seconds, escapes call IDs in logs, but it is still a public unauthenticated endpoint, so also limit it at your HTTPS ingress), the `keepAlive` request and its interval, the
permission set a real tenant needs, and Entra Agent ID mailboxes (any mailbox you can read with `Calendars.Read` works).

## Deploy (invite mode)

Needs `az` (logged in), `python3` 3.10+, rights to create resources, role assignments and Entra app registrations.

```bash
# 1. Infrastructure, Entra app, bot. Writes infra/out/teams-admin.ps1 and stops.
infra/deploy.sh --name tvm --location westeurope

# 2. A Teams admin runs infra/out/teams-admin.ps1, licenses the resource account
#    and assigns it a service number (admin centers). Note the resource account ObjectId.

# 3. Same script again: voice agent, telephony binding, Event Grid route, ACS consent.
infra/deploy.sh --name tvm --location westeurope --resource-account-id <ObjectId> --phone +353XXXXXXXXX
```

Re-running is safe. Add `--lockdown` to switch the Foundry public endpoint off (see Networking).
Other options: `--subscription`, `--acs-data-location` (must match the Teams tenant data location),
`--agent-name`.

Step 2 cannot be scripted from Azure: it needs a Teams admin, a Teams Phone license and a number.

## What gets created

| Resource | Purpose |
| --- | --- |
| Foundry account (AIServices) and project | Hosts the voice agent. Local auth disabled, Entra only. |
| Voice agent (CLI `setup`) | `VoiceAgentDefinition`, managed `gpt-realtime` by default. |
| ACS resource | Teams/PSTN call signalling and media. |
| Project connection `acs` | Category `AzureCommunicationServices`, target is the ACS endpoint, ResourceId in metadata. |
| Entra app (single tenant) and Azure Bot | The bot's Teams calling channel; the app ID is also the resource account's application ID. |
| VNet, NSG, private endpoint, 3 private DNS zones | Private path to Foundry. |
| Event Grid system topic and `incoming-call` subscription | Routes `Microsoft.Communication.IncomingCall` to the binding's `incoming_call_url`. |
| ACS server consent | Without it, calls commonly return Busy. |
| Azure AI User role for the person who deploys | Data-plane rights for the CLI (Owner does not include them). |

## Networking

Most of this estate cannot be private, and the template says so rather than pretending:

| Component | Exposure |
| --- | --- |
| ACS | Public. ACS has no private endpoint support. Teams and PSTN reach it from the internet. |
| Azure Bot (Teams channel) | Public by design. Its webhook is `https://eventgrid.azure.net`. |
| Event Grid to Foundry | Event Grid calls the binding's `incoming_call_url` on the Foundry endpoint. |
| Foundry | Private endpoint and DNS zones exist. The public endpoint is **on by default** so incoming calls work. |

`--lockdown` sets Foundry `publicNetworkAccess` to Disabled. **Unverified:** whether Event Grid delivery and the
ACS media bridge still work with it off. Test a call right after, and re-run without `--lockdown` if it fails.
With it off, run the CLI from inside the VNet (a VM, Bastion or a peered network).

## Wake and sleep words

The agent starts every call silent (there is no greeting). It speaks only after it hears a wake word, and
goes silent again, until the next wake word, when it hears a sleep word. Defaults: wake `hey assistant`,
sleep `go quiet`. Change them with comma-separated environment variables before running `deploy.sh` or `setup`:

```bash
WAKE_WORDS="hey bob,ok bob" SLEEP_WORDS="bob stop" teams-voice setup --update-agent
```

Set `WAKE_WORDS=` (empty) to turn trigger mode off. After changing words, publish a new agent version with
`--update-agent` (`deploy.sh` accepts it too).

**Limit:** this is done in the agent's instructions, because Foundry runs the call and the managed realtime model
decides when to speak. It is not a hard gate. The model can occasionally answer when it should stay silent, or
miss a wake word that was transcribed badly. A guaranteed gate needs code between the transcript and the voice,
which means a hosted-agent conversation engine (text in, text out, empty text while asleep). That is a larger build.

## Scheduled and invited calls

* **Someone in a Teams call invites the agent:** supported in principle. Add the resource account's phone number as a
  participant in the call or meeting; it arrives as an ordinary incoming call. Needs the inviter to be allowed to
  dial out to phone numbers. Not documented by Microsoft for this setup, so test it.
* **Agent joins a scheduled meeting on its own:** see "Calendar mode" above (Graph, agent's Outlook calendar). It joins, but live
  voice is not connected yet. A JSON-file schedule is not built. The SDK also has outbound call jobs
  (`telephony.create_call_job`, with a `schedule`), but the destination must be an E.164 number, so it cannot join by link,
  and a Teams dial-in number asks for a conference ID that the SDK shows no way to enter.

## CLI

```bash
set -a; . .env; set +a          # written by deploy.sh
teams-voice calls [--all]       # list calls
teams-voice watch               # log call start/end; ends calls over MAX_CALL_SECONDS (default 7200)
teams-voice end <call-id>
```

## Tests

```bash
pip install -e ".[dev]" && pytest     # fakes for Foundry, no Azure calls
```

## Unverified (check on the first real run)

* **Teams meeting use.** Microsoft documents calling the resource account number directly. Adding the number
  to a meeting as a phone participant dials it, so it should arrive as an ordinary incoming call. Not documented.
* **Event Grid route.** The portal's "Automatic configuration" (Channels > Phone numbers > Microsoft Teams) sets up
  incoming-call delivery itself. `deploy.sh` instead creates the subscription to `incoming_call_url` with `az`.
  Foundry's docs do not describe that exact subscription. If it fails or duplicates, use the portal option.
* **Project connection.** Bicep sets `authType: ApiKey` with the ACS key. Compare it with a connection made in the portal
  (`az rest --method get` on the connection) if `setup` rejects it.
* **Bot and resource account.** The app has no client secret. Microsoft's guide creates one; add it only if the bot needs it.
* **Preview API and the SDK pin.** Voice agents use `allow_preview=True` and the SDK surface changes between releases.
  Checked on 2026-12-28: only 2.10.x has everything this code uses. 2.7.0 lacks the Teams binding models, and 2.11.0 and
  2.12.x no longer have `create_binding`, `list_calls`, `end_call` or `CreateTeamsPhoneExtensibilityTelephonyBindingRequest`.
  `requirements.txt` and `pyproject.toml` therefore pin `>=2.10.0,<2.11`. Moving to 2.12 means rewriting `foundry.py` against its new telephony API.
  Calendar mode uses no Foundry SDK, so it does not depend on this pin.
* Nothing here has run against a real subscription. The Bicep compiles; the script ran against a stub `az`.

## Troubleshooting

* `setup` fails with 401/403 right after deploy: the Azure AI User role is still propagating. Re-run.
* Calls return Busy: ACS server consent is missing. `teams-voice consent` (needs `ACS_ACCESS_KEY` in the environment).
* No incoming call reaches Foundry: check the Event Grid subscription's delivery status, and that the resource account
  has a service number and the Phone Resource Account license.
