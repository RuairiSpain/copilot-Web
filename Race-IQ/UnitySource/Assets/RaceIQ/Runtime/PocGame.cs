using RaceIQ.Core;
using UnityEngine;
using UnityEngine.UI;

namespace RaceIQ.Poc
{
    public sealed class PocGame : MonoBehaviour
    {
        [SerializeField] private PocPlayer player;
        [SerializeField] private PocInput input;
        [SerializeField] private PocMovingPlatform platform;
        [SerializeField] private PocHammer hammer;
        [SerializeField] private Transform start;
        [SerializeField] private Transform checkpointSpawn;
        [SerializeField] private Collider checkpoint;
        [SerializeField] private Collider finish;
        [SerializeField] private Text timer;
        [SerializeField] private Text status;
        [SerializeField] private float fallHeight = -4f;
        private readonly Race race = new Race();
        private bool hasFocus = true;

        public void Configure(PocPlayer runner, PocInput controls, PocMovingPlatform movingPlatform, PocHammer swingingHammer,
            Transform startPoint, Transform checkpointPoint, Collider checkpointArea, Collider finishArea, Text timerText, Text statusText)
        {
            player = runner;
            input = controls;
            platform = movingPlatform;
            hammer = swingingHammer;
            start = startPoint;
            checkpointSpawn = checkpointPoint;
            checkpoint = checkpointArea;
            finish = finishArea;
            timer = timerText;
            status = statusText;
        }

        private void Start()
        {
            Time.fixedDeltaTime = 1f / Race.TicksPerSecond;
            RestartRace();
        }

        private void FixedUpdate()
        {
            if (!hasFocus) return;
            if (input.ConsumeRestart()) RestartRace();
            MovementInput move = input.Consume();
            bool intent = Mathf.Abs(move.Direction) > 0.01f || move.JumpPressed;
            race.Step(intent);
            if (input.ConsumeRecovery()) race.Fall();
            float raceTime = (float)race.ElapsedTicks / Race.TicksPerSecond;
            platform.SetRaceTime(raceTime, false);
            hammer.SetRaceTime(raceTime, false);
            Physics.SyncTransforms();

            if (race.ShouldRespawn)
            {
                player.Respawn(race.CheckpointReached ? checkpointSpawn.position : start.position);
                input.Clear();
            }
            else if (race.Phase == RacePhase.Racing)
            {
                player.Step(move, Time.fixedDeltaTime);
                hammer.CheckImpact(player);
                Vector3 center = player.Body.bounds.center;
                if (checkpoint.bounds.Contains(center)) race.ReachCheckpoint();
                if (finish.bounds.Contains(center)) race.Finish();
                if (player.transform.position.y < fallHeight) race.Fall();
            }
            UpdateHud();
        }

        public void RestartRace()
        {
            race.Restart();
            input.Clear();
            platform.SetRaceTime(0f, true);
            hammer.SetRaceTime(0f, true);
            Physics.SyncTransforms();
            player.Respawn(start.position);
            UpdateHud();
        }

        private void UpdateHud()
        {
            if (timer != null) timer.text = Race.FormatTime(race.ElapsedTicks);
            if (status == null) return;
            if (!hasFocus) status.text = "PAUSED";
            else if (race.Phase == RacePhase.Ready) status.text = "Move or jump to start";
            else if (race.Phase == RacePhase.Recovering) status.text = "Respawning...";
            else if (race.Phase == RacePhase.Finished) status.text = "FINISHED! Press R or Restart";
            else status.text = race.CheckpointReached ? "Checkpoint reached!" : "Reach the checkpoint";
        }

        private void OnApplicationFocus(bool focus)
        {
            hasFocus = focus;
            if (!focus && input != null) input.Clear();
            if (status != null) UpdateHud();
        }
    }

}
