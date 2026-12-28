using RaceIQ.Core;
using UnityEngine;

namespace RaceIQ.Poc
{
    public sealed class PocMovingPlatform : MonoBehaviour
    {
        [SerializeField] private float travel = 2.1f;
        [SerializeField] private float period = 5f;
        [SerializeField] private float phase = -1.5707963f;
        private Vector3 origin;

        public Vector3 Delta { get; private set; }

        private void Awake() { origin = transform.position; }

        public void SetRaceTime(float time, bool reset)
        {
            Vector3 next = origin + Vector3.right * (travel * Oscillation.Sample(time, period, phase));
            Delta = reset ? Vector3.zero : next - transform.position;
            transform.position = next;
        }
    }
}
