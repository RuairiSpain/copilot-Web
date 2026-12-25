# UX and accessibility

Desktop: A/D or arrows move, Space jumps, Shift/S slides, R restarts. Controller:
left stick moves, south button jumps, east button slides; menu exposes pause,
restart and checkpoint recovery. No manual camera.

Touch: left/right pads on the left, jump/slide on the right. Support simultaneous
movement+jump, held slide, pointer capture and cancellation. Clear held input on
blur, visibility change and pointer cancellation to prevent stuck movement.
Use configurable button size/position with safe-area insets and handedness.

Landscape is preferred, but browser orientation lock is not universally available.
Portrait shows a rotate hint while keeping pause/settings usable; do not assume
orientation can be forced. Browser full-screen and sound start after a gesture.

HUD: elapsed time, best, medal target and checkpoint-relative progress. Progress
uses ordered route/checkpoint traversal, not raw X alone. Colour is supplemented
with shapes, labels and icons. Results offer retry, practice and settings.

Options: auto-run, fixed slower-hazard preset, reduced camera motion,
reduced particles, sound/music levels and touch layout. Use the four closed
profiles in game design. Auto-run starts only after an explicit Start gesture:
no direction moves right, held left moves left and held right moves right.
Slide does not stop auto-run; pause does. Restart returns to Ready.
Reduced motion and control layouts do not create competitive categories.

Touch targets are at least 48 CSS-pixel-equivalent units on the displayed canvas,
with configurable scaling, no overlap and safe-area padding. Verify at least
three simultaneous pointers for move/jump/slide. Latched input affects the next
simulation tick (<=16.7ms simulation latency); actual browser-to-display latency
is measured separately with timestamp logs and high-speed video when available.
Do not infer physical latency from simulation ticks alone.

Onboarding teaches one action at a time. Pause on tab focus loss in solo play.
Checkpoint recovery is always reachable from pause, including while attached to
a rope or ledge. Save/replay errors are readable, not hidden behind a spinner.
