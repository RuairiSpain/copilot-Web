using UnityEngine;

namespace RaceIQ.Poc
{
    public sealed class PocCamera : MonoBehaviour
    {
        [SerializeField] private Transform target;
        private Vector3 velocity;

        public void Configure(Transform player) { target = player; }

        private void LateUpdate()
        {
            if (target == null) return;
            Vector3 desired = new Vector3(target.position.x + 2f, target.position.y + 5.5f, -20f);
            transform.position = Vector3.SmoothDamp(transform.position, desired, ref velocity, 0.22f);
            transform.rotation = Quaternion.Euler(12f, 0f, 0f);
        }
    }
}
