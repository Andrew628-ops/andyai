import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.config import Settings


class SettingsTests(unittest.TestCase):
    def settings(self, values):
        with patch.dict(os.environ, values, clear=True), patch("app.config.load_dotenv"):
            return Settings.from_env()

    def test_groq_is_default_and_never_uses_the_openai_key(self):
        settings = self.settings({"GROQ_API_KEY": "groq-test", "OPENAI_API_KEY": "openai-test"})
        self.assertEqual(settings.provider, "groq")
        self.assertEqual(settings.api_key, "groq-test")
        self.assertEqual(settings.model, "openai/gpt-oss-20b")
        self.assertNotIn("groq-test", repr(settings))
        self.assertFalse(self.settings({"OPENAI_API_KEY": "openai-test"}).api_key)

    def test_openai_selection_keeps_its_own_settings(self):
        settings = self.settings({
            "AI_PROVIDER": "openai", "GROQ_API_KEY": "groq-test",
            "OPENAI_API_KEY": "openai-test", "GROQ_MODEL": "groq-model",
        })
        self.assertEqual(settings.api_key, "openai-test")
        self.assertEqual(settings.model, "gpt-5-mini")
        self.assertEqual(settings.responses_url, "https://api.openai.com/v1/responses")

    def test_custom_model_and_prompt(self):
        settings = self.settings({
            "AI_PROVIDER": " GROQ ", "GROQ_API_KEY": " groq-test ",
            "GROQ_MODEL": "custom-model", "SYSTEM_PROMPT": "Be brief.",
        })
        self.assertEqual(settings.api_key, "groq-test")
        self.assertEqual(settings.model, "custom-model")
        self.assertEqual(settings.system_prompt, "Be brief.")

    def test_unknown_provider_is_rejected_before_a_request(self):
        with self.assertRaisesRegex(ValueError, "groq or openai"):
            self.settings({"AI_PROVIDER": "unknown"})

    def test_environment_overrides_env_file(self):
        with tempfile.TemporaryDirectory() as directory:
            env_file = Path(directory) / ".env"
            env_file.write_text("AI_PROVIDER=groq\nGROQ_API_KEY=file-key\nGROQ_MODEL=file-model\n")
            with patch.dict(os.environ, {"GROQ_API_KEY": "environment-key"}, clear=True):
                settings = Settings.from_env(env_file)
                self.assertEqual(settings.api_key, "environment-key")
                self.assertEqual(settings.model, "file-model")

    def test_example_file_contains_no_credentials(self):
        from dotenv import dotenv_values

        values = dotenv_values(Path(__file__).resolve().parents[1] / ".env.example")
        self.assertFalse(any(value for name, value in values.items() if name.endswith("_API_KEY")))


if __name__ == "__main__":
    unittest.main()
