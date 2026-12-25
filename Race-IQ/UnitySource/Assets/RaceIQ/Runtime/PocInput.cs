using System.Collections.Generic;
using RaceIQ.Core;
using UnityEngine;
using UnityEngine.InputSystem;

namespace RaceIQ.Poc
{
    public enum TouchAction { Left, Right, Jump, Slide, Restart, Recover }

    public sealed class PocInput : MonoBehaviour
    {
        private readonly HashSet<int> left = new HashSet<int>();
        private readonly HashSet<int> right = new HashSet<int>();
        private readonly HashSet<int> jump = new HashSet<int>();
        private readonly HashSet<int> slide = new HashSet<int>();
        private bool jumpQueued;
        private bool restartQueued;
        private bool recoveryQueued;
        private float keyboardDirection;
        private bool keyboardJump;
        private bool keyboardSlide;

        private void Update()
        {
            Keyboard keyboard = Keyboard.current;
            if (keyboard == null)
            {
                keyboardDirection = 0f;
                keyboardJump = false;
                keyboardSlide = false;
                return;
            }

            keyboardDirection = (keyboard.dKey.isPressed || keyboard.rightArrowKey.isPressed ? 1f : 0f)
                - (keyboard.aKey.isPressed || keyboard.leftArrowKey.isPressed ? 1f : 0f);
            keyboardJump = keyboard.spaceKey.isPressed;
            keyboardSlide = keyboard.leftShiftKey.isPressed || keyboard.rightShiftKey.isPressed || keyboard.sKey.isPressed;
            if (keyboard.spaceKey.wasPressedThisFrame) jumpQueued = true;
            if (keyboard.rKey.wasPressedThisFrame) restartQueued = true;
            if (keyboard.backspaceKey.wasPressedThisFrame) recoveryQueued = true;
        }

        public MovementInput Consume()
        {
            float direction = Mathf.Clamp(keyboardDirection + (right.Count > 0 ? 1f : 0f) - (left.Count > 0 ? 1f : 0f), -1f, 1f);
            var input = new MovementInput
            {
                Direction = direction,
                JumpPressed = jumpQueued,
                JumpHeld = keyboardJump || jump.Count > 0,
                SlideHeld = keyboardSlide || slide.Count > 0
            };
            jumpQueued = false;
            return input;
        }

        public bool ConsumeRestart()
        {
            bool result = restartQueued;
            restartQueued = false;
            return result;
        }

        public void QueueRestart() { restartQueued = true; }

        public bool ConsumeRecovery()
        {
            bool result = recoveryQueued;
            recoveryQueued = false;
            return result;
        }

        public void SetTouch(TouchAction action, int pointer, bool down)
        {
            if (action == TouchAction.Restart)
            {
                if (down) QueueRestart();
                return;
            }
            if (action == TouchAction.Recover)
            {
                if (down) recoveryQueued = true;
                return;
            }
            HashSet<int> held = action == TouchAction.Left ? left
                : action == TouchAction.Right ? right
                : action == TouchAction.Jump ? jump : slide;
            if (down)
            {
                if (held.Add(pointer) && action == TouchAction.Jump) jumpQueued = true;
            }
            else held.Remove(pointer);
        }

        public void Clear()
        {
            left.Clear();
            right.Clear();
            jump.Clear();
            slide.Clear();
            keyboardDirection = 0f;
            keyboardJump = false;
            keyboardSlide = false;
            jumpQueued = false;
            restartQueued = false;
            recoveryQueued = false;
        }

        private void OnApplicationFocus(bool focus)
        {
            if (!focus) Clear();
        }

        private void OnDisable() { Clear(); }
    }

}
