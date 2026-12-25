using System;

namespace RaceIQ.Core
{
    public static class Oscillation
    {
        public static float Sample(float time, float period, float phaseRadians)
        {
            if (period <= 0f || float.IsNaN(period) || float.IsInfinity(period))
                throw new ArgumentOutOfRangeException(nameof(period));
            return (float)Math.Sin((2d * Math.PI * time / period) + phaseRadians);
        }
    }
}
