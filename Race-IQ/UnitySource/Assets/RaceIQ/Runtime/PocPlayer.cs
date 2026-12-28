using RaceIQ.Core;
using UnityEngine;

namespace RaceIQ.Poc
{
    [RequireComponent(typeof(CharacterController))]
    public sealed class PocPlayer : MonoBehaviour
    {
        [SerializeField] private LayerMask groundMask = ~0;
        [SerializeField] private Transform visual;
        [SerializeField] private Transform leftLeg;
        [SerializeField] private Transform rightLeg;
        [SerializeField] private Transform leftArm;
        [SerializeField] private Transform rightArm;
        [SerializeField] private MovementSettings settings = new MovementSettings();
        private Movement movement;
        private CharacterController body;
        private PocMovingPlatform support;
        private readonly Collider[] clearanceHits = new Collider[16];
        private float animationTime;
        private float facing = 1f;
        private const float StandingHeight = 2f;
        private const float SlidingHeight = 1f;

        public CharacterController Body { get { return body; } }

        private void Awake()
        {
            body = GetComponent<CharacterController>();
            movement = new Movement(settings);
        }

        public void ConfigureVisual(Transform root, Transform legA, Transform legB, Transform armA, Transform armB)
        {
            visual = root;
            leftLeg = legA;
            rightLeg = legB;
            leftArm = armA;
            rightArm = armB;
        }

        public void Step(MovementInput input, float delta)
        {
            bool grounded = body.isGrounded;
            PocMovingPlatform priorSupport = grounded ? support : null;
            if (priorSupport != null) body.Move(priorSupport.Delta);

            bool canStand = CanStand();
            movement.Step(input, grounded, canStand, delta);
            if (movement.JumpedThisStep && priorSupport != null)
                movement.AddHorizontalVelocity(Mathf.Clamp(priorSupport.Delta.x / delta, -settings.RunSpeed, settings.RunSpeed));
            body.height = movement.Sliding ? SlidingHeight : StandingHeight;
            body.center = new Vector3(0f, body.height * 0.5f, 0f);

            Vector3 motion = new Vector3(movement.HorizontalSpeed, movement.VerticalSpeed, 0f) * delta;
            CollisionFlags flags = body.Move(motion);
            if ((flags & CollisionFlags.Above) != 0) movement.StopUpwardMovement();
            Vector3 position = transform.position;
            position.z = 0f;
            transform.position = position;
            support = FindSupport();

            if (Mathf.Abs(input.Direction) > 0.01f) facing = Mathf.Sign(input.Direction);
            Animate(delta);
        }

        public void Hit(float horizontal, float vertical)
        {
            support = null;
            movement.Hit(Mathf.Clamp(horizontal, -12f, 12f), Mathf.Clamp(vertical, 0f, 12f));
        }

        public void Respawn(Vector3 position)
        {
            body.enabled = false;
            transform.position = new Vector3(position.x, position.y, 0f);
            body.enabled = true;
            body.height = StandingHeight;
            body.center = Vector3.up;
            movement.Reset();
            support = null;
        }

        private PocMovingPlatform FindSupport()
        {
            RaycastHit hit;
            if (Physics.Raycast(transform.position + Vector3.up * 0.2f, Vector3.down, out hit, 0.4f, groundMask, QueryTriggerInteraction.Ignore))
                return hit.collider.GetComponentInParent<PocMovingPlatform>();
            return null;
        }

        private bool CanStand()
        {
            if (!movement.Sliding) return true;
            Vector3 bottom = transform.position + Vector3.up * SlidingHeight;
            Vector3 top = transform.position + Vector3.up * (StandingHeight - body.radius);
            int count = Physics.OverlapCapsuleNonAlloc(bottom, top, body.radius * 0.95f,
                clearanceHits, groundMask, QueryTriggerInteraction.Ignore);
            if (count == clearanceHits.Length) return false;
            for (int i = 0; i < count; i++)
                if (clearanceHits[i] != body) return false;
            return true;
        }

        private void Animate(float delta)
        {
            if (visual == null) return;
            animationTime += delta * Mathf.Abs(movement.HorizontalSpeed) * 2f;
            float swing = Mathf.Sin(animationTime) * Mathf.Clamp01(Mathf.Abs(movement.HorizontalSpeed) / 4f) * 40f;
            visual.localRotation = Quaternion.Euler(0f, facing < 0f ? 180f : 0f, movement.Sliding ? 65f * facing : 0f);
            if (leftLeg != null) leftLeg.localRotation = Quaternion.Euler(swing, 0f, 0f);
            if (rightLeg != null) rightLeg.localRotation = Quaternion.Euler(-swing, 0f, 0f);
            if (leftArm != null) leftArm.localRotation = Quaternion.Euler(-swing, 0f, 0f);
            if (rightArm != null) rightArm.localRotation = Quaternion.Euler(swing, 0f, 0f);
        }
    }
}
