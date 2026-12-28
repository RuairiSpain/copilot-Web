# Scope: audio bridge for calendar mode

Status: scoping only. Nothing here is built. Effort figures are my estimates, not from Microsoft. Facts from
Microsoft pages are linked; anything the pages do not state is listed under "Not known".

## 1. The problem

Calendar mode joins a Teams meeting with Graph **service-hosted** media, so the agent is in the roster but cannot hear
or speak to a voice agent. To talk, the bot needs **application-hosted** media: it receives the meeting audio frames,
sends them to a Foundry voice agent, and plays the reply back into the meeting.

```
Teams meeting <--(Graph call, app-hosted media)--> media bot <--(WebSocket)--> Foundry voice agent
   20 ms frames, PCM16 16 kHz both ways           resample, gate, buffer       Voice Live protocol
```

## 2. What Microsoft says (and the flags that matter)

| Topic | Fact | Source |
| --- | --- | --- |
| Suitability | "Real-time Media bots are not recommended for AI agent scenarios." The platform is "in developer preview". | [media concepts](https://learn.microsoft.com/en-us/microsoftteams/platform/bots/calls-and-meetings/real-time-media-concepts), [requirements](https://learn.microsoft.com/en-us/microsoftteams/platform/bots/calls-and-meetings/requirements-considerations-application-hosted-media-bots) |
| Language | Must be C#/.NET (page names .NET 6.0). "C++ and Node.js APIs don't support access to real-time media." No Python. | requirements |
| Host | Production: Windows Server guest OS in Azure (Cloud Service, Service Fabric/VMSS, IaaS VM or AKS). Not an Azure web app. | requirements |
| Network | Each VM instance needs its own public IP and a public port. | requirements |
| Calls pinned | A call stays on the VM that created it. Stopping the VM ends its calls. | requirements |
| Package | `Microsoft.Graph.Communications.Calls.Media` NuGet; must be the latest version or under three months old. | requirements |
| Audio | 16 kHz, 16 bit, 20 ms frames (320 samples, 640 bytes). Platform handles SILK/G.722. | media concepts |
| Permission | `Calls.AccessMedia.All` in addition to a join permission. | [Graph create call](https://learn.microsoft.com/en-us/graph/api/application-post-calls?view=graph-rest-1.0) |
| Voice Live (model route) | `wss://<resource>.services.ai.azure.com/voice-live/realtime?api-version=...&model=...`, Entra bearer token, scope `https://ai.azure.com/.default`. Same events as the Azure OpenAI Realtime API. | [Voice Live how-to](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/voice-live-how-to) |
| Voice Live (agent route) | `wss://{project-endpoint}/agents/{agent-name}/endpoint/protocols/voice?api-version=v1`. **The two pages disagree on the agent URL form.** | [configure voice agent](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/configure-voice-agent) |
| Voice Live audio | Input 16 kHz or 24 kHz (`input_audio_sampling_rate`, default 24 kHz). Output defaults to 24 kHz PCM. | Voice Live how-to |
| Wake word support | `turn_detection.create_response=false` returns transcription without replies. Streaming input transcription models exist. | Voice Live how-to |
| Barge-in | `interrupt_response` (default true on Azure semantic VAD) and `auto_truncate`. | Voice Live how-to |

The Voice Live input accepting 16 kHz means the inbound path needs no resampling. Only the 24 kHz reply needs
downsampling to 16 kHz (my inference, not stated by either page).

### Not known (each is a spike question, section 6)

- Whether the bot hears its own voice in the audio it receives, and whether audio arrives mixed or per speaker.
- How many simultaneous calls one VM handles, and the latency to expect.
- The exact client event names for sending audio, receiving audio, speech start, and cancel. The pages point to the
  Azure OpenAI Realtime reference but do not list them.
- Which Voice Live agent URL is current, and the token scope for the agent route.
- Whether the Foundry agent route accepts an external audio client at all, or only the model route does.
- Whether the Graph call SDK sends `keepAlive` itself or the app must.
- Whether Voice Live is reachable through a private endpoint.

## 3. Options

| | A. .NET media bot + Voice Live | B. Phone dial-in from the calendar scheduler | C. ACS Calling SDK as a Teams guest |
| --- | --- | --- | --- |
| Idea | Build the Graph media bot described above | Scheduler starts a Foundry outbound call job to the meeting's dial-in number | A headless client joins the meeting by link as an ACS identity and exposes raw audio |
| Voice works | Yes, if the spike passes | Yes, reuses the invite-mode voice path | Unknown |
| Blocker | Large new .NET service, Windows hosting | Teams dial-in asks for a conference ID typed as digits; the SDK shows no way to send digits | Not verified that raw audio access exists for a server-side client; guest joins wait in the lobby |
| Public exposure | Public IP and media ports per VM | None beyond invite mode | None of your own, if it runs in a browser host |
| Effort (my estimate) | 4 to 6 weeks, one engineer | 2 to 4 days to find out; small if digits work | Unknown; 1 week spike |
| Microsoft guidance | Developer preview, "not recommended" for AI agents | Supported telephony | Not assessed |

Option B is the cheapest route to a speaking agent in a scheduled meeting. It depends on one unanswered question
(can digits be sent), so test that before committing to A.

## 4. Recommendation

1. Run two short spikes in parallel (section 6): **B-spike** (can a Foundry outbound call send the conference ID?) and
   **A-spike** (a C# bot that joins with app-hosted media and echoes audio).
2. Decide after the spikes. If B works, stop there: it is simpler and keeps the network private. If B fails and
   calendar-driven voice is still wanted, build A.
3. Do not start A as a full build first. The platform is a developer preview and Microsoft advises against it for AI agents.

## 5. If A is built: design

Components:

- **Control plane (existing Python, `calendar_join/`)**: reads the calendar, reconciles meetings, decides join and leave.
  Its `joiner.py` stops calling Graph directly and calls the bridge instead.
- **Media bridge (new .NET service on Windows)**: owns the Graph call and the media session, because the media blob
  that Graph needs is created inside the process that will receive the audio. It exposes a private HTTP API:
  `POST /calls {joinUrl, tenantId, eventId}`, `GET /calls/{id}`, `DELETE /calls/{id}`.
- **Graph notifications** move to the bridge, which is on a public IP anyway. The Python callback receiver goes away or
  becomes status only. Notification JWT validation becomes mandatory, because the bridge acts on them.

Per call, the bridge:

1. Opens a Voice Live WebSocket with a managed-identity token, sets input to 16 kHz PCM16 and turn detection with
   `create_response=false`.
2. Pushes each 640-byte frame to the socket; reads transcription events.
3. Runs the wake/sleep state machine (section 5.1) and sends `response.create` only while awake.
4. Receives 24 kHz reply audio, downsamples to 16 kHz, cuts 20 ms frames, queues them to the media player.
5. On speech-started from the model, flushes the playback queue and cancels the response, so the agent stops when people talk.

### 5.1 Wake and sleep words become a real gate

With `create_response=false`, the model never answers on its own. The bridge sees the transcript, detects the wake
word, then asks for a response. That replaces the current prompt-only approach, which can answer when it should not.
Cost: a wake word is only noticed after the transcript arrives, so the first reply is slightly later.

### 5.2 Work breakdown (my estimates, one engineer who knows C#)

| # | Task | Days |
| --- | --- | --- |
| 1 | Spikes (section 6) | 3 to 5 |
| 2 | Bridge skeleton: join, media session, health, auth to control plane | 4 to 6 |
| 3 | Voice Live client: session setup, audio in/out, events, reconnect | 4 to 6 |
| 4 | Audio path: resample, frame timing, jitter buffer, barge-in flush, echo handling | 5 to 8 |
| 5 | Wake/sleep state machine on transcripts | 2 to 3 |
| 6 | Graph notification handling with JWT validation, keepAlive if needed | 3 to 4 |
| 7 | Python control-plane change (joiner calls bridge) and tests | 2 to 3 |
| 8 | Infra: Windows VM(s) in Bicep, public IP, NSG, certificate, DNS, managed identities, deploy script | 4 to 6 |
| 9 | Tests: fake media source, recorded-audio replay, failure and restart cases | 4 to 5 |
| 10 | Real-tenant validation, load check, docs | 4 to 6 |

Total about 35 to 52 working days. Lower end assumes the spike finds no surprises.

### 5.3 Infra and network consequences

- A Windows VM with a public IP and media ports per instance. This works against the goal of few public endpoints, but
  Microsoft requires it. Foundry stays private only if Voice Live works over its private endpoint (not known).
- A call lives on one VM. If the VM stops, its calls end, and the scheduler's reconcile loop is the recovery path.
- Cost drivers: the VM, Voice Live per-minute usage (token estimates: about 10 input and 20 output tokens per audio
  second for OpenAI models), and Speech charges billed separately. No per-minute price is stated on the pages.

### 5.4 Risks

| Risk | Effect | Handling |
| --- | --- | --- |
| Developer preview, "not recommended" for AI agents | Breaking changes, no support path | Pin NuGet version, keep the bridge thin, plan three-monthly updates |
| Bot hears its own audio | Echo loop, the agent answers itself | Spike item; use per-speaker audio or a half-duplex gate if needed |
| Barge-in latency | Agent talks over people | Flush queue on speech-started; measure |
| Consent and compliance | An AI listens to and processes meeting audio | Policy and notice decision before any real meeting; data-region check for Voice Live |
| One call per VM, pinned | Capacity and recovery | Start with one call per VM; document the limit |
| Public notification endpoint | Spoofed call events | JWT validation, ingress limits |
| SDK split | Python invite mode pins `azure-ai-projects` 2.10.x, while the Foundry voice-agent docs reference 2.11+ | The bridge is C# and does not use that package; keep the pin until invite mode is ported |

## 6. Spikes (do these first)

**A-spike, 3 to 5 days.** A minimal C# bot on one Windows VM: join a test meeting with app-hosted media, log received
frames, play a tone, echo the audio back, then connect to Voice Live and speak one reply.
Answers: own-audio echo, mixed or per-speaker audio, latency, frame timing, whether `keepAlive` is automatic, Graph
permissions that a real tenant needs, lobby behavior, and which Voice Live URL works.

**B-spike, 1 to 2 days.** From Foundry, create an outbound call job to a Teams meeting's dial-in number.
Answers: whether the call connects, and whether any mechanism (structured inputs, an agent tool, DTMF) can enter the
conference ID. Needs a tenant with audio conferencing.

**C-spike, optional, 1 week.** ACS Calling SDK joining a Teams meeting by link: is raw audio available to a headless client?

Pass criteria for A: a spoken question in a test meeting is answered within about two seconds, the agent stops within
half a second when interrupted, and a 30 minute call runs without dropping.

## 7. Decisions needed from you

1. Is a Windows VM with a public IP acceptable for calendar mode?
2. Is C# ownership acceptable, since the bridge cannot be Python?
3. Run the B-spike first (cheap), or go straight to the A-spike?
4. Is there a policy or consent position on an AI agent hearing meeting audio?
