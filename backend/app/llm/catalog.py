"""List prices, used to estimate what each call costs."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Price:
    """USD per million tokens. Thinking tokens are billed as output."""

    input: float
    output: float

    def cost(self, input_tokens: int, output_tokens: int) -> float:
        return (input_tokens * self.input + output_tokens * self.output) / 1_000_000


# ai.google.dev/gemini-api/docs/pricing, standard paid tier, valid from 1 January 2027.
# The free tier bills nothing; we report list price so a bank sees what the service would cost.
_PRICES = {
    "gemini-3.8-flash": Price(1.50, 7.50),
    "gemini-3.6-flash": Price(1.50, 7.50),
    "gemini-3.5-flash-lite": Price(0.30, 2.50),
    "gemini-3.1-flash-lite": Price(0.25, 1.50),
}
# An unlisted model is priced as the dearest one we know, so cost is never understated.
_UNKNOWN = Price(1.50, 7.50)


def price_of(model: str) -> Price:
    return _PRICES.get(model, _UNKNOWN)
