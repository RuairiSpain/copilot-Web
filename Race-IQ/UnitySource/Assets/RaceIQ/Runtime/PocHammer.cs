using RaceIQ.Core;
using UnityEngine;

namespace RaceIQ.Poc
{
    public sealed class PocHammer : MonoBehaviour
    {
        [SerializeField] private float angle = 55f;
        [SerializeField] private float period = 3f;
        [SerializeField] private float phase;
        [SerializeField] private Collider impactArea;
        [SerializeField] private float horizontalImpact = 6f;
        [SerializeField] private float verticalImpact = 5f;
        private int cooldown;

        public void Configure(Collider area) { impactArea = area; }

        public void SetRaceTime(float time, bool reset)
        {
            transform.localRotation = Quaternion.Euler(0f, 0f, angle * Oscillation.Sample(time, period, phase));
            if (reset) cooldown = 0;
            else if (cooldown > 0) cooldown--;
        }

        public void CheckImpact(PocPlayer player)
        {
            if (cooldown > 0 || impactArea == null || !impactArea.bounds.Intersects(player.Body.bounds)) return;
            float direction = player.transform.position.x < impactArea.bounds.center.x ? -1f : 1f;
            player.Hit(direction * horizontalImpact, verticalImpact);
            cooldown = 30;
        }
    }
}
