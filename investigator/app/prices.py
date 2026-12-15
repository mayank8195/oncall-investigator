"""What model calls cost, from their token counts (PROJECT.md 4D).

US dollars per million tokens, from Anthropic's price list (October 2026).
A cache read costs a tenth of the input price, a cache write (5-minute
cache) 1.25 times it. Thinking is billed as output, so it is in `output`.

Haiku 5.5 has a second tier: a request whose prompt is over 100K tokens
costs five times as much, all of it. The loop keeps prompts under that line
(D69), and a call past it is priced at the higher rate.
"""

from dataclasses import dataclass

from app.model import Usage


@dataclass(frozen=True)
class Price:
    input: float
    output: float
    # A prompt over this many tokens is billed at the `long` prices
    long_from: int | None = None
    long: "Price | None" = None


PRICES = {
    "claude-haiku-5-5": Price(0.10, 0.50, long_from=100_000, long=Price(0.50, 2.50)),
    "claude-sonnet-5-5": Price(2.00, 10.00),
    "claude-opus-5-5": Price(4.00, 20.00),
}

CACHE_READ = 0.1
CACHE_WRITE = 1.25


def cost(model: str, usage: Usage) -> float:
    """The cost of one call, in US dollars. Unknown models raise, rather than
    count as free."""
    price = PRICES[model]
    if price.long_from is not None and usage.prompt > price.long_from:
        price = price.long
    per_token = price.input / 1e6
    return (
        usage.input * per_token
        + usage.cache_read * per_token * CACHE_READ
        + usage.cache_write * per_token * CACHE_WRITE
        + usage.output * price.output / 1e6
    )
