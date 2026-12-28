import json
import os
from pathlib import Path
import subprocess
import unittest


INFRA = Path(__file__).resolve().parents[1]
BICEP = os.environ.get("BICEP_BIN", "bicep")


class ScaffoldTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def compile_file(command, filename):
            result = subprocess.run(
                [BICEP, command, str(INFRA / filename), "--stdout"],
                check=True,
                capture_output=True,
                text=True,
            )
            if result.stderr:
                raise AssertionError(f"Bicep diagnostics: {result.stderr}")
            return json.loads(result.stdout)

        cls.template = compile_file("build", "main.bicep")
        compiled_parameters = compile_file("build-params", "main.example.bicepparam")
        cls.parameters = json.loads(compiled_parameters["parametersJson"])

    def test_workloads_are_opt_in(self):
        for flag, module in (
            ("deployAml", "workspace"),
            ("deployStage", "stageFunction"),
            ("deployProd", "prodFunction"),
        ):
            with self.subTest(flag=flag):
                self.assertFalse(self.template["parameters"][flag]["defaultValue"])
                self.assertFalse(self.parameters["parameters"][flag]["value"])
                self.assertEqual(
                    self.template["resources"][module]["condition"],
                    f"[parameters('{flag}')]",
                )

    def test_environment_boundaries(self):
        resources = self.template["resources"]
        for module, group in (
            ("workspace", "dev"),
            ("stageFunction", "stage"),
            ("prodFunction", "prod"),
            ("stageIdentity", "stage"),
            ("prodIdentity", "prod"),
            ("publisherIdentity", "shared"),
        ):
            with self.subTest(module=module):
                self.assertEqual(
                    resources[module]["resourceGroup"],
                    f"[parameters('resourceGroups').{group}]",
                )
        self.assertNotEqual(
            resources["stageFunction"]["properties"]["parameters"]["identityId"],
            resources["prodFunction"]["properties"]["parameters"]["identityId"],
        )

    def test_workspace_is_private_with_restricted_managed_network(self):
        nested = self.template["resources"]["workspace"]["properties"]["template"]
        properties = nested["resources"]["workspace"]["properties"]
        self.assertEqual(properties["publicNetworkAccess"], "Disabled")
        self.assertEqual(
            properties["managedNetwork"]["isolationMode"], "AllowOnlyApprovedOutbound"
        )

    def test_function_apps_are_disabled_and_have_no_inline_storage_key(self):
        for name in ("stageFunction", "prodFunction"):
            with self.subTest(name=name):
                nested = self.template["resources"][name]["properties"]["template"]
                app = nested["resources"]["app"]
                properties = app["properties"]
                self.assertFalse(properties["enabled"])
                self.assertEqual(properties["publicNetworkAccess"], "Disabled")
                self.assertTrue(properties["httpsOnly"])
                self.assertTrue(properties["vnetRouteAllEnabled"])
                self.assertTrue(properties["vnetContentShareEnabled"])
                settings = {s["name"]: s["value"] for s in properties["siteConfig"]["appSettings"]}
                self.assertEqual(settings["AzureWebJobsStorage__credential"], "managedidentity")
                self.assertIn("@Microsoft.KeyVault(SecretUri=", settings["WEBSITE_CONTENTAZUREFILECONNECTIONSTRING"])
                self.assertEqual(settings["WEBSITE_SKIP_CONTENTSHARE_VALIDATION"], "1")
                self.assertNotIn("AzureWebJobsStorage", settings)


if __name__ == "__main__":
    unittest.main()
