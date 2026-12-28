using System;

namespace RaceIQ.Core
{
    public struct MovementInput
    {
        public float Direction;
        public bool JumpPressed;
        public bool JumpHeld;
        public bool SlideHeld;
    }

    [Serializable]
    public sealed class MovementSettings
    {
        public float RunSpeed = 7f;
        public float Acceleration = 35f;
        public float AirAcceleration = 20f;
        public float Gravity = 25f;
        public float JumpSpeed = 10f;
        public float JumpReleaseFactor = 0.5f;
        public float CoyoteTime = 0.12f;
        public float JumpBufferTime = 0.15f;
    }

    public sealed class Movement
    {
        private readonly MovementSettings settings;
        private float coyoteRemaining = -1f;
        private float jumpBufferRemaining = -1f;
        private bool jumpCut;

        public float HorizontalSpeed { get; private set; }
        public float VerticalSpeed { get; private set; }
        public bool Sliding { get; private set; }
        public bool JumpedThisStep { get; private set; }

        public Movement(MovementSettings settings)
        {
            this.settings = settings ?? throw new ArgumentNullException(nameof(settings));
        }

        public void Step(MovementInput input, bool grounded, bool canStand, float delta)
        {
            if (delta <= 0f || float.IsNaN(delta) || float.IsInfinity(delta))
                throw new ArgumentOutOfRangeException(nameof(delta));

            JumpedThisStep = false;
            if (grounded)
            {
                coyoteRemaining = settings.CoyoteTime;
                if (VerticalSpeed < 0f) VerticalSpeed = -2f;
            }
            else
            {
                coyoteRemaining -= delta;
            }

            if (input.JumpPressed) jumpBufferRemaining = settings.JumpBufferTime;

            Sliding = input.SlideHeld || (Sliding && !canStand);

            float direction = Math.Max(-1f, Math.Min(1f, input.Direction));
            float acceleration = grounded ? settings.Acceleration : settings.AirAcceleration;
            HorizontalSpeed = MoveTowards(HorizontalSpeed, direction * settings.RunSpeed, acceleration * delta);

            if (jumpBufferRemaining >= 0f && coyoteRemaining >= 0f)
            {
                VerticalSpeed = settings.JumpSpeed;
                jumpBufferRemaining = -1f;
                coyoteRemaining = -1f;
                jumpCut = false;
                JumpedThisStep = true;
            }
            else
            {
                jumpBufferRemaining -= delta;
            }

            if (VerticalSpeed > 0f && !input.JumpHeld && !jumpCut)
            {
                VerticalSpeed *= settings.JumpReleaseFactor;
                jumpCut = true;
            }

            VerticalSpeed -= settings.Gravity * delta;
        }

        public void Hit(float horizontal, float vertical)
        {
            HorizontalSpeed = horizontal;
            VerticalSpeed = Math.Max(0f, vertical);
            coyoteRemaining = -1f;
            jumpBufferRemaining = -1f;
            jumpCut = true;
        }

        public void AddHorizontalVelocity(float velocity)
        {
            HorizontalSpeed += velocity;
        }

        public void StopUpwardMovement()
        {
            if (VerticalSpeed > 0f) VerticalSpeed = 0f;
        }

        public void Reset()
        {
            HorizontalSpeed = 0f;
            VerticalSpeed = 0f;
            Sliding = false;
            JumpedThisStep = false;
            coyoteRemaining = -1f;
            jumpBufferRemaining = -1f;
            jumpCut = false;
        }

        private static float MoveTowards(float current, float target, float maxDelta)
        {
            if (Math.Abs(target - current) <= maxDelta) return target;
            return current + Math.Sign(target - current) * maxDelta;
        }
    }
}
