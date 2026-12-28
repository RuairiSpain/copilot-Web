# Performance plan

**No performance has been measured.** All values below are proposed gate budgets.

| Metric | Proposed target |
| --- | --- |
| Active play | 60 FPS target; minimum sustained 30 FPS |
| Frame time | p95 <=33.3ms on minimum tier; report p50/p95/p99 |
| Initial compressed download | <=25MB slice |
| Peak application memory | <=256MB provisional; report measurement method |
| Visible draw calls | <=150 provisional |
| Concurrent ghosts | 1 slice; later validate 3 opponents |
| Replay storage | <=2MB per 180s race after encoding |

Establish minimum device/browser tier during A0: physical mid-range Android,
oldest intended iPhone, desktop Chrome/Edge/Firefox and macOS Safari, all with
exact OS/browser versions. Documentation compatibility floors are not a device
test matrix. Native and browser profiling need separate reports.

Benchmark a production build after warm-up over three full runs per device.
Record device, resolution, quality settings, editor/package versions, build hash,
FPS percentiles, longest stalls, memory, loading bytes/time and thermal behaviour.
Include water, all obstacles and ghost simultaneously; idle-menu FPS is not
acceptance evidence. Instrument browser frame intervals and use Unity profiler
captures for diagnostics; do not confuse Development-build overhead with release.

Test first load, cached reload, network-disconnected reload and update between
races. If minimum tier misses the budget, reduce shadows/overdraw/particle counts
and use pooled hazards before redesigning physics. Engine decision remains
reversible until A0 demonstrates representative visual load and touch response.

A0 names exact devices and accepts representative active play only if p95 frame
time is <=33.3ms, the build loads successfully, multi-touch works and the initial
payload fits the proposed 25MB cap. Record empty and representative build sizes.
If that cap or memory budget proves unrealistic, require an explicit documented
budget revision before B02, rather than quietly claiming a pass. At 30Hz render,
two 60Hz simulation ticks normally run per frame; over four requires the explicit
offline suspension policy in PHYSICS.md, not dropped active ticks.
