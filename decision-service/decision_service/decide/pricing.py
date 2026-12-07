"""Model names and list prices. Plain Python, so the CLI can read them without the decide extras."""

from __future__ import annotations

MODELS = {"haiku": "claude-haiku-5-5", "sonnet": "claude-sonnet-5-5", "fake": "fake"}
# USD per million tokens (input, output) by prompt size: (largest prompt, input, output); list prices, Dec 2026
PRICES = {
    "claude-haiku-5-5": [(100_000, 0.10, 0.50), (None, 0.50, 2.50)],
    "claude-sonnet-5-5": [(None, 2.00, 10.00)],
    "fake": [(None, 0.0, 0.0)],
}


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float | None:
    for ceiling, price_in, price_out in PRICES.get(model, []):
        if ceiling is None or input_tokens <= ceiling:
            return round((input_tokens * price_in + output_tokens * price_out) / 1_000_000, 6)
    return None
