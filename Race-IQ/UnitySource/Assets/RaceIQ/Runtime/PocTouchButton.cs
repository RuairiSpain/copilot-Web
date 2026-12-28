using System.Collections.Generic;
using UnityEngine;
using UnityEngine.EventSystems;

namespace RaceIQ.Poc
{
    public sealed class PocTouchButton : MonoBehaviour, IPointerDownHandler, IPointerUpHandler, IPointerExitHandler
    {
        [SerializeField] private PocInput input;
        [SerializeField] private TouchAction action;
        private readonly HashSet<int> activePointers = new HashSet<int>();

        public void Configure(PocInput target, TouchAction touchAction)
        {
            input = target;
            action = touchAction;
        }

        public void OnPointerDown(PointerEventData eventData)
        {
            activePointers.Add(eventData.pointerId);
            input.SetTouch(action, eventData.pointerId, true);
        }

        public void OnPointerUp(PointerEventData eventData) { Release(eventData.pointerId); }
        public void OnPointerExit(PointerEventData eventData) { Release(eventData.pointerId); }

        private void Release(int pointer)
        {
            activePointers.Remove(pointer);
            if (input != null) input.SetTouch(action, pointer, false);
        }

        private void OnDisable()
        {
            if (input != null)
                foreach (int pointer in activePointers) input.SetTouch(action, pointer, false);
            activePointers.Clear();
        }
    }
}
