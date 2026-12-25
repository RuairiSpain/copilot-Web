using UnityEngine;
using UnityEngine.InputSystem.UI;

namespace RaceIQ.Poc
{
    [RequireComponent(typeof(InputSystemUIInputModule))]
    public sealed class PocUiSetup : MonoBehaviour
    {
        private void Awake()
        {
            var inputModule = GetComponent<InputSystemUIInputModule>();
            if (inputModule.actionsAsset == null) inputModule.AssignDefaultActions();
        }
    }
}
