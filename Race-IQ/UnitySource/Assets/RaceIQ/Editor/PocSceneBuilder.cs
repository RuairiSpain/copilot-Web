using System;
using RaceIQ.Poc;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.EventSystems;
using UnityEngine.InputSystem.UI;
using UnityEngine.SceneManagement;
using UnityEngine.UI;

namespace RaceIQ.Editor
{
    public static class PocSceneBuilder
    {
        private const string Output = "Assets/RaceIQ/Generated";
        private const string ScenePath = Output + "/RaceIQ-POC.unity";

        [MenuItem("Race IQ/Create POC Scene")]
        public static void CreateScene()
        {
            if (AssetDatabase.LoadAssetAtPath<SceneAsset>(ScenePath) != null &&
                !EditorUtility.DisplayDialog("Race IQ", "Replace the existing generated POC scene?", "Replace", "Cancel"))
                return;
            if (!EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo()) return;

            EnsureFolder("Assets", "RaceIQ");
            EnsureFolder("Assets/RaceIQ", "Generated");
            var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);

            Material floor = Material("Floor", new Color(0.17f, 0.72f, 0.91f));
            Material trim = Material("Trim", new Color(1f, 0.68f, 0.12f));
            Material hazard = Material("Hazard", new Color(0.98f, 0.22f, 0.28f));
            Material skin = Material("Skin", new Color(1f, 0.76f, 0.49f));
            Material clothes = Material("Clothes", new Color(0.48f, 0.27f, 0.88f));
            Material water = Material("Water", new Color(0.13f, 0.48f, 0.78f));
            Material marker = Material("Marker", new Color(0.35f, 0.9f, 0.35f));

            Box("Start platform", new Vector3(3f, -0.5f, 0f), new Vector3(10f, 1f, 3f), floor);
            Box("Hammer platform", new Vector3(15.1f, -0.5f, 0f), new Vector3(9.8f, 1f, 3f), floor);
            Box("Finish platform", new Vector3(31.3f, -0.5f, 0f), new Vector3(10f, 1f, 3f), floor);
            GameObject waterPlane = Box("Water (visual only)", new Vector3(17f, -4.5f, 0f), new Vector3(50f, 0.3f, 12f), water);
            UnityEngine.Object.DestroyImmediate(waterPlane.GetComponent<Collider>());

            GameObject platformObject = Box("Moving platform", new Vector3(22.8f, -0.3f, 0f), new Vector3(2.4f, 1f, 3f), trim);
            var platform = platformObject.AddComponent<PocMovingPlatform>();

            GameObject hammerRoot = new GameObject("Swinging hammer");
            hammerRoot.transform.position = new Vector3(13f, 4f, 0f);
            Part(PrimitiveType.Cube, "Hammer arm", hammerRoot.transform, new Vector3(0f, -1.5f, 0f), new Vector3(0.25f, 3f, 0.25f), trim, false);
            GameObject head = Part(PrimitiveType.Sphere, "Hammer head", hammerRoot.transform, new Vector3(0f, -3f, 0f), new Vector3(1.5f, 1.5f, 1.5f), hazard, true);
            head.GetComponent<Collider>().isTrigger = true;
            var hammer = hammerRoot.AddComponent<PocHammer>();
            hammer.Configure(head.GetComponent<Collider>());

            var start = new GameObject("Start point").transform;
            start.position = new Vector3(0f, 0.05f, 0f);
            var checkpointSpawn = new GameObject("Checkpoint spawn").transform;
            checkpointSpawn.position = new Vector3(18.4f, 0.05f, 0f);
            Collider checkpoint = Trigger("Checkpoint", new Vector3(18.4f, 1f, 0f), new Vector3(1.5f, 3f, 3f));
            Collider finish = Trigger("Finish", new Vector3(34f, 1f, 0f), new Vector3(1f, 3f, 3f));
            Box("Checkpoint flag", new Vector3(18.4f, 1.8f, 1.3f), new Vector3(0.15f, 3.6f, 0.15f), marker);
            Box("Finish flag", new Vector3(34f, 1.8f, 1.3f), new Vector3(0.15f, 3.6f, 0.15f), trim);

            GameObject playerObject = new GameObject("Runner");
            playerObject.transform.position = start.position;
            var controller = playerObject.AddComponent<CharacterController>();
            controller.height = 2f;
            controller.radius = 0.4f;
            controller.center = Vector3.up;
            controller.stepOffset = 0.25f;
            var player = playerObject.AddComponent<PocPlayer>();
            Transform visual = new GameObject("Visual").transform;
            visual.SetParent(playerObject.transform, false);
            Part(PrimitiveType.Sphere, "Head", visual, new Vector3(0f, 1.55f, 0f), Vector3.one * 0.75f, skin, false);
            Part(PrimitiveType.Capsule, "Body", visual, new Vector3(0f, 0.9f, 0f), new Vector3(0.7f, 0.45f, 0.5f), clothes, false);
            Transform legA = Part(PrimitiveType.Capsule, "Left leg", visual, new Vector3(-0.2f, 0.27f, 0f), new Vector3(0.22f, 0.27f, 0.22f), trim, false).transform;
            Transform legB = Part(PrimitiveType.Capsule, "Right leg", visual, new Vector3(0.2f, 0.27f, 0f), new Vector3(0.22f, 0.27f, 0.22f), trim, false).transform;
            Transform armA = Part(PrimitiveType.Capsule, "Left arm", visual, new Vector3(-0.45f, 0.95f, 0f), new Vector3(0.18f, 0.28f, 0.18f), skin, false).transform;
            Transform armB = Part(PrimitiveType.Capsule, "Right arm", visual, new Vector3(0.45f, 0.95f, 0f), new Vector3(0.18f, 0.28f, 0.18f), skin, false).transform;
            player.ConfigureVisual(visual, legA, legB, armA, armB);

            GameObject lightObject = new GameObject("Sun");
            Light light = lightObject.AddComponent<Light>();
            light.type = LightType.Directional;
            lightObject.transform.rotation = Quaternion.Euler(50f, -30f, 0f);
            RenderSettings.ambientLight = Color.white * 0.7f;
            RenderSettings.skybox = null;

            GameObject cameraObject = new GameObject("Main Camera");
            cameraObject.tag = "MainCamera";
            var camera = cameraObject.AddComponent<Camera>();
            camera.clearFlags = CameraClearFlags.SolidColor;
            camera.backgroundColor = new Color(0.42f, 0.75f, 0.95f);
            camera.fieldOfView = 50f;
            cameraObject.transform.position = new Vector3(2f, 5.5f, -20f);
            cameraObject.AddComponent<PocCamera>().Configure(playerObject.transform);

            GameObject gameObject = new GameObject("Race");
            var input = gameObject.AddComponent<PocInput>();
            var game = gameObject.AddComponent<PocGame>();
            Text timer;
            Text status;
            CreateUi(input, out timer, out status);
            game.Configure(player, input, platform, hammer, start, checkpointSpawn, checkpoint, finish, timer, status);

            if (!EditorSceneManager.SaveScene(scene, ScenePath))
                throw new InvalidOperationException("Could not save Race IQ scene at " + ScenePath);
            AssetDatabase.SaveAssets();
            Debug.Log("Created " + ScenePath + ". Add it to the Web build profile.");
        }

        private static void CreateUi(PocInput input, out Text timer, out Text status)
        {
            GameObject canvasObject = new GameObject("HUD", typeof(RectTransform), typeof(Canvas), typeof(CanvasScaler), typeof(GraphicRaycaster));
            canvasObject.GetComponent<Canvas>().renderMode = RenderMode.ScreenSpaceOverlay;
            var scaler = canvasObject.GetComponent<CanvasScaler>();
            scaler.uiScaleMode = CanvasScaler.ScaleMode.ScaleWithScreenSize;
            scaler.referenceResolution = new Vector2(1280f, 720f);
            scaler.matchWidthOrHeight = 0.5f;
            Transform canvas = canvasObject.transform;
            timer = Label("Timer", canvas, "00:00.000", new Vector2(0.5f, 1f), new Vector2(0f, -45f), new Vector2(320f, 60f), 38);
            status = Label("Status", canvas, "Move or jump to start", new Vector2(0.5f, 1f), new Vector2(0f, -100f), new Vector2(650f, 52f), 25);
            TouchButton(canvas, input, "LEFT", TouchAction.Left, new Vector2(0f, 0f), new Vector2(95f, 85f));
            TouchButton(canvas, input, "RIGHT", TouchAction.Right, new Vector2(0f, 0f), new Vector2(245f, 85f));
            TouchButton(canvas, input, "JUMP", TouchAction.Jump, new Vector2(1f, 0f), new Vector2(-95f, 85f));
            TouchButton(canvas, input, "SLIDE", TouchAction.Slide, new Vector2(1f, 0f), new Vector2(-245f, 85f));
            TouchButton(canvas, input, "RESTART", TouchAction.Restart, new Vector2(1f, 1f), new Vector2(-90f, -50f));
            TouchButton(canvas, input, "RECOVER", TouchAction.Recover, new Vector2(1f, 1f), new Vector2(-235f, -50f));

            GameObject events = new GameObject("EventSystem", typeof(EventSystem), typeof(InputSystemUIInputModule), typeof(PocUiSetup));
            events.GetComponent<InputSystemUIInputModule>().deselectOnBackgroundClick = false;
        }

        private static void TouchButton(Transform parent, PocInput input, string text, TouchAction action, Vector2 anchor, Vector2 position)
        {
            GameObject button = new GameObject(text, typeof(RectTransform), typeof(CanvasRenderer), typeof(Image), typeof(PocTouchButton));
            button.transform.SetParent(parent, false);
            var rect = button.GetComponent<RectTransform>();
            rect.anchorMin = anchor;
            rect.anchorMax = anchor;
            rect.pivot = new Vector2(0.5f, 0.5f);
            rect.anchoredPosition = position;
            rect.sizeDelta = new Vector2(130f, 90f);
            button.GetComponent<Image>().color = new Color(0.08f, 0.12f, 0.25f, 0.8f);
            button.GetComponent<PocTouchButton>().Configure(input, action);
            Label("Label", button.transform, text, new Vector2(0.5f, 0.5f), Vector2.zero, rect.sizeDelta, 22);
        }

        private static Text Label(string name, Transform parent, string value, Vector2 anchor, Vector2 position, Vector2 size, int fontSize)
        {
            GameObject label = new GameObject(name, typeof(RectTransform), typeof(CanvasRenderer), typeof(Text));
            label.transform.SetParent(parent, false);
            var rect = label.GetComponent<RectTransform>();
            rect.anchorMin = anchor;
            rect.anchorMax = anchor;
            rect.anchoredPosition = position;
            rect.sizeDelta = size;
            var text = label.GetComponent<Text>();
            text.font = Resources.GetBuiltinResource<Font>("LegacyRuntime.ttf");
            if (text.font == null) throw new InvalidOperationException("Unity's built-in UI font is unavailable.");
            text.text = value;
            text.fontSize = fontSize;
            text.alignment = TextAnchor.MiddleCenter;
            text.color = Color.white;
            text.raycastTarget = false;
            return text;
        }

        private static Collider Trigger(string name, Vector3 position, Vector3 size)
        {
            var obj = new GameObject(name);
            obj.transform.position = position;
            var box = obj.AddComponent<BoxCollider>();
            box.isTrigger = true;
            box.size = size;
            return box;
        }

        private static GameObject Box(string name, Vector3 position, Vector3 size, Material material)
        {
            GameObject obj = GameObject.CreatePrimitive(PrimitiveType.Cube);
            obj.name = name;
            obj.transform.position = position;
            obj.transform.localScale = size;
            obj.GetComponent<Renderer>().sharedMaterial = material;
            return obj;
        }

        private static GameObject Part(PrimitiveType type, string name, Transform parent, Vector3 position, Vector3 scale, Material material, bool keepCollider)
        {
            GameObject obj = GameObject.CreatePrimitive(type);
            obj.name = name;
            obj.transform.SetParent(parent, false);
            obj.transform.localPosition = position;
            obj.transform.localScale = scale;
            obj.GetComponent<Renderer>().sharedMaterial = material;
            if (!keepCollider) UnityEngine.Object.DestroyImmediate(obj.GetComponent<Collider>());
            return obj;
        }

        private static Material Material(string name, Color color)
        {
            string path = Output + "/" + name + ".mat";
            var existing = AssetDatabase.LoadAssetAtPath<Material>(path);
            if (existing != null) return existing;
            Shader shader = Shader.Find("Universal Render Pipeline/Lit");
            if (shader == null) throw new InvalidOperationException("URP Lit shader not found. Create the project from a Unity URP template.");
            var material = new Material(shader);
            material.color = color;
            AssetDatabase.CreateAsset(material, path);
            return material;
        }

        private static void EnsureFolder(string parent, string child)
        {
            if (!AssetDatabase.IsValidFolder(parent + "/" + child)) AssetDatabase.CreateFolder(parent, child);
        }
    }
}
