"""Compares the app's estimate of tokens with what a model really counts, for fixed samples of what the app sends.

    cd src/backend && PYTHONPATH=. uv run --no-sync python ../scripts/check-token-estimate.py http://127.0.0.1:1234/v1 granite-4.1-3b

Each sample is one request for one token. The starting numbers of model_limits.py come from this (docs/development.md).
"""

import json
import sys
from unittest import mock

import httpx

from earth_explorer import agents, model_limits, models, tools

PROSE = ("The survey area lies at the northern edge of the Tarim Basin. Seismic lines were recorded between 2011 and 2014, and "
         "reprocessed later to improve the image of the deeper carbonates. Porosity was measured on cores of six wells. ")
CHINESE = "塔里木盆地是中国最大的内陆盆地，位于新疆南部。研究区的地震资料采集于二零一一年至二零一四年，后来重新处理。"
RUSSIAN = "Таримский бассейн расположен на северо-западе Китая. Сейсмические профили были записаны в 2011 году. "


def samples() -> dict[str, str]:
    box = tools.Toolbox(mock.Mock(), mock.Mock(), mock.Mock())
    allowed = box.permissions()
    numbers = "\n".join(f"well-{n},{41 + n * 0.01371:.5f},{80 + n * 0.02113:.5f},{1200 + n * 7},{n * 0.137:.3f}" for n in range(60))
    return {
        "English text": PROSE * 12, "Chinese text": CHINESE * 20, "Russian text": RUSSIAN * 12,
        "table of numbers": "name,latitude,longitude,depth,porosity\n" + numbers,
        "system prompt": models.system_prompt(agents.BUILT_IN["general"], allowed, box),
        "tool definitions": json.dumps(box.definitions(allowed), ensure_ascii=False),
    }


def main(url: str, model: str) -> None:
    def counted(text: str) -> int:
        response = httpx.post(f"{url}/chat/completions", timeout=120, json={
            "model": model, "messages": [{"role": "user", "content": text}], "max_tokens": 1, "stream": False})
        response.raise_for_status()
        return response.json()["usage"]["prompt_tokens"]

    around = counted("a")
    print(f"{'sample':18} {'characters':>10} {'tokens':>7} {'estimate':>8}  estimate / tokens")
    for name, text in samples().items():
        real, guess = counted(text) - around + 1, model_limits.text_tokens(text)
        print(f"{name:18} {len(text):10,} {real:7,} {guess:8,}  {guess / real:.2f}")


if __name__ == "__main__":
    main(*sys.argv[1:3])
