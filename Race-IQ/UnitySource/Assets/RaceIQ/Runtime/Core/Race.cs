namespace RaceIQ.Core
{
    public enum RacePhase
    {
        Ready,
        Racing,
        Recovering,
        Finished
    }

    public sealed class Race
    {
        public const int TicksPerSecond = 60;
        public const int RecoveryTicks = 45;
        private int recoveryRemaining;

        public RacePhase Phase { get; private set; } = RacePhase.Ready;
        public int ElapsedTicks { get; private set; }
        public bool CheckpointReached { get; private set; }
        public bool ShouldRespawn { get; private set; }

        public void Step(bool startIntent)
        {
            ShouldRespawn = false;
            if (Phase == RacePhase.Ready && startIntent) Phase = RacePhase.Racing;
            if (Phase != RacePhase.Racing && Phase != RacePhase.Recovering) return;

            ElapsedTicks++;
            if (Phase == RacePhase.Recovering && --recoveryRemaining <= 0)
            {
                Phase = RacePhase.Racing;
                ShouldRespawn = true;
            }
        }

        public void ReachCheckpoint()
        {
            if (Phase == RacePhase.Racing) CheckpointReached = true;
        }

        public void Fall()
        {
            if (Phase != RacePhase.Racing) return;
            Phase = RacePhase.Recovering;
            recoveryRemaining = RecoveryTicks;
        }

        public bool Finish()
        {
            if (Phase != RacePhase.Racing || !CheckpointReached) return false;
            Phase = RacePhase.Finished;
            return true;
        }

        public void Restart()
        {
            Phase = RacePhase.Ready;
            ElapsedTicks = 0;
            CheckpointReached = false;
            recoveryRemaining = 0;
            ShouldRespawn = false;
        }

        public static string FormatTime(int ticks)
        {
            long milliseconds = (long)ticks * 1000 / TicksPerSecond;
            long minutes = milliseconds / 60000;
            long seconds = milliseconds / 1000 % 60;
            long fraction = milliseconds % 1000;
            return string.Format("{0:00}:{1:00}.{2:000}", minutes, seconds, fraction);
        }
    }
}
