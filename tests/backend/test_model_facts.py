"""What a server says about a model, for the chat header and the Models view: size, quantization, context."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock

from earth_explorer import models

OLLAMA_SHOW = {
    "capabilities": ["completion", "tools", "thinking"],
    "details": {"parameter_size": "56.8B", "quantization_level": "nvfp4", "runner": "mlx"},
    "model_info": {"general.parameter_count": 56822918947, "qwen4_moe.context_length": 1048576},
    "parameters": "top_p                          0.95\ntemperature                    1\ntop_k                          20",
}
STUDIO = {"models": [{
    "type": "llm", "key": "nuextract-2.0-8b", "quantization": {"name": "Q4_K_S", "bits_per_weight": 4},
    "params_string": "8B", "max_context_length": 128000, "format": "gguf", "capabilities": {"vision": True},
}]}


def answers(table):
    async def fetch(_client, _server, method, path, **_options):
        return table.get((method, path))
    return fetch


class ModelFactsTest(unittest.TestCase):
    def read(self, table, model):
        server = SimpleNamespace(url=f"http://127.0.0.1:{len(table)}/v1", headers={})
        with mock.patch.object(models, "fetch_json", answers(table)):
            return asyncio.run(models.read_abilities(None, server, [model]))[model]["facts"]

    def test_ollama(self):
        facts = self.read({("GET", "/api/version"): {"version": "0.30"}, ("POST", "/api/show"): OLLAMA_SHOW},
                          "qwen4:35b-a3b-nvfp4")
        self.assertEqual(facts, {"parameters": "56.8B", "quantization": "nvfp4", "runner": "mlx", "context": 1048576,
                                 "temperature": "1"})

    def test_lm_studio(self):
        facts = self.read({("GET", "/api/v1/models"): STUDIO}, "nuextract-2.0-8b")
        self.assertEqual(facts, {"parameters": "8B", "quantization": "Q4_K_S", "runner": "gguf", "context": 128000})

    def test_only_short_texts_and_numbers(self):
        self.assertEqual(models.model_facts("x" * 100, None, "", -1, None), {"parameters": "x" * 40})


if __name__ == "__main__":
    unittest.main()
