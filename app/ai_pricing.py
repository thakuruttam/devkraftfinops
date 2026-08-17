"""
AI/LLM token pricing catalog and calculator.

All prices are USD per 1,000,000 tokens unless stated. Prices are reference
snapshots as of early 2026 — providers change pricing with new model releases.
Update the MODELS list to refresh.

Tiers
-----
  frontier   — top-of-line reasoning (Opus, o1/o3, Gemini 2.5 Pro, Llama 405B)
  flagship   — best general-purpose (Sonnet, GPT-4.1/4o, Mistral Large)
  efficient  — fast and inexpensive (Haiku, GPT-4o-mini, Flash, Llama 70B)
  lite       — minimum-cost workhorses (Haiku 3.5, Flash-Lite, DeepSeek, 8B class)
  embedding  — embeddings only (single price)

Optimisation knobs modelled
---------------------------
  cache_read_mult   — multiplier on input_per_m for cache HITs (cheaper)
  cache_write_mult  — multiplier on input_per_m for cache WRITEs (premium)
  batch_discount    — fractional discount applied to both rates when using
                      provider Batch / Async API (typically 0.5 = 50% off)
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from typing import Optional


@dataclass
class Model:
    id: str
    name: str
    provider: str
    tier: str
    context_window: int
    input_per_m: float
    output_per_m: float
    cache_read_mult: Optional[float] = None   # None = no caching support
    cache_write_mult: Optional[float] = None
    batch_discount: Optional[float] = None    # None = no batch API
    available_via: tuple = ()
    notes: str = ""

    def to_dict(self):
        d = asdict(self)
        d["available_via"] = list(self.available_via)
        return d


# ---------------------------------------------------------------------------
# CATALOG
# ---------------------------------------------------------------------------

MODELS: list[Model] = [
    # ----- Anthropic -------------------------------------------------------
    Model(
        id="claude-opus-4-7", name="Claude Opus 4.7 (1M context)",
        provider="Anthropic", tier="frontier",
        context_window=1_000_000, input_per_m=15.00, output_per_m=75.00,
        cache_read_mult=0.10, cache_write_mult=1.25, batch_discount=0.50,
        available_via=("Anthropic API", "AWS Bedrock", "GCP Vertex AI"),
        notes="Latest Opus. Extended thinking + 1M context. Premium reasoning.",
    ),
    Model(
        id="claude-opus-4-5", name="Claude Opus 4.5",
        provider="Anthropic", tier="frontier",
        context_window=200_000, input_per_m=15.00, output_per_m=75.00,
        cache_read_mult=0.10, cache_write_mult=1.25, batch_discount=0.50,
        available_via=("Anthropic API", "AWS Bedrock", "GCP Vertex AI"),
    ),
    Model(
        id="claude-sonnet-4-6", name="Claude Sonnet 4.6",
        provider="Anthropic", tier="flagship",
        context_window=1_000_000, input_per_m=3.00, output_per_m=15.00,
        cache_read_mult=0.10, cache_write_mult=1.25, batch_discount=0.50,
        available_via=("Anthropic API", "AWS Bedrock", "GCP Vertex AI"),
        notes="Best price/performance. Default for production agentic workloads.",
    ),
    Model(
        id="claude-sonnet-4-5", name="Claude Sonnet 4.5",
        provider="Anthropic", tier="flagship",
        context_window=200_000, input_per_m=3.00, output_per_m=15.00,
        cache_read_mult=0.10, cache_write_mult=1.25, batch_discount=0.50,
        available_via=("Anthropic API", "AWS Bedrock", "GCP Vertex AI"),
    ),
    Model(
        id="claude-haiku-4-5", name="Claude Haiku 4.5",
        provider="Anthropic", tier="efficient",
        context_window=200_000, input_per_m=1.00, output_per_m=5.00,
        cache_read_mult=0.10, cache_write_mult=1.25, batch_discount=0.50,
        available_via=("Anthropic API", "AWS Bedrock", "GCP Vertex AI"),
        notes="Fast and cheap; near-Sonnet quality on classification/routing.",
    ),
    Model(
        id="claude-haiku-3-5", name="Claude Haiku 3.5",
        provider="Anthropic", tier="lite",
        context_window=200_000, input_per_m=0.80, output_per_m=4.00,
        cache_read_mult=0.10, cache_write_mult=1.25, batch_discount=0.50,
        available_via=("Anthropic API", "AWS Bedrock", "GCP Vertex AI"),
    ),

    # ----- OpenAI ----------------------------------------------------------
    Model(
        id="o1", name="OpenAI o1",
        provider="OpenAI", tier="frontier",
        context_window=200_000, input_per_m=15.00, output_per_m=60.00,
        cache_read_mult=0.50, batch_discount=0.50,
        available_via=("OpenAI API", "Azure OpenAI"),
        notes="Reasoning model — output bills include hidden reasoning tokens.",
    ),
    Model(
        id="o3-mini", name="OpenAI o3-mini",
        provider="OpenAI", tier="flagship",
        context_window=200_000, input_per_m=1.10, output_per_m=4.40,
        cache_read_mult=0.50, batch_discount=0.50,
        available_via=("OpenAI API", "Azure OpenAI"),
        notes="Reasoning model. Strong on math/code at fraction of o1 cost.",
    ),
    Model(
        id="gpt-4.1", name="GPT-4.1",
        provider="OpenAI", tier="flagship",
        context_window=1_000_000, input_per_m=2.00, output_per_m=8.00,
        cache_read_mult=0.25, batch_discount=0.50,
        available_via=("OpenAI API", "Azure OpenAI"),
        notes="1M context with strong instruction-following and tool use.",
    ),
    Model(
        id="gpt-4o", name="GPT-4o",
        provider="OpenAI", tier="flagship",
        context_window=128_000, input_per_m=2.50, output_per_m=10.00,
        cache_read_mult=0.50, batch_discount=0.50,
        available_via=("OpenAI API", "Azure OpenAI"),
    ),
    Model(
        id="gpt-4o-mini", name="GPT-4o mini",
        provider="OpenAI", tier="lite",
        context_window=128_000, input_per_m=0.15, output_per_m=0.60,
        cache_read_mult=0.50, batch_discount=0.50,
        available_via=("OpenAI API", "Azure OpenAI"),
        notes="Workhorse for high-volume classification, summarisation, OCR clean-up.",
    ),
    Model(
        id="text-embedding-3-large", name="Embedding 3-large",
        provider="OpenAI", tier="embedding",
        context_window=8_192, input_per_m=0.13, output_per_m=0.0,
        batch_discount=0.50,
        available_via=("OpenAI API", "Azure OpenAI"),
    ),
    Model(
        id="text-embedding-3-small", name="Embedding 3-small",
        provider="OpenAI", tier="embedding",
        context_window=8_192, input_per_m=0.02, output_per_m=0.0,
        batch_discount=0.50,
        available_via=("OpenAI API", "Azure OpenAI"),
    ),

    # ----- Google ----------------------------------------------------------
    Model(
        id="gemini-2.5-pro", name="Gemini 2.5 Pro",
        provider="Google", tier="frontier",
        context_window=2_000_000, input_per_m=1.25, output_per_m=10.00,
        cache_read_mult=0.25, batch_discount=0.50,
        available_via=("AI Studio", "GCP Vertex AI"),
        notes="≤200K-token requests; >200K rates are ~2× ($2.50/$15).",
    ),
    Model(
        id="gemini-2.5-flash", name="Gemini 2.5 Flash",
        provider="Google", tier="flagship",
        context_window=1_000_000, input_per_m=0.30, output_per_m=2.50,
        cache_read_mult=0.25, batch_discount=0.50,
        available_via=("AI Studio", "GCP Vertex AI"),
    ),
    Model(
        id="gemini-2.5-flash-lite", name="Gemini 2.5 Flash-Lite",
        provider="Google", tier="lite",
        context_window=1_000_000, input_per_m=0.10, output_per_m=0.40,
        cache_read_mult=0.25, batch_discount=0.50,
        available_via=("AI Studio", "GCP Vertex AI"),
    ),
    Model(
        id="gemini-1.5-pro", name="Gemini 1.5 Pro",
        provider="Google", tier="flagship",
        context_window=2_000_000, input_per_m=1.25, output_per_m=5.00,
        cache_read_mult=0.25, batch_discount=0.50,
        available_via=("AI Studio", "GCP Vertex AI"),
    ),
    Model(
        id="gemini-1.5-flash", name="Gemini 1.5 Flash",
        provider="Google", tier="lite",
        context_window=1_000_000, input_per_m=0.075, output_per_m=0.30,
        cache_read_mult=0.25, batch_discount=0.50,
        available_via=("AI Studio", "GCP Vertex AI"),
    ),
    Model(
        id="text-embedding-004", name="Text Embedding 004",
        provider="Google", tier="embedding",
        context_window=2_048, input_per_m=0.025, output_per_m=0.0,
        available_via=("AI Studio", "GCP Vertex AI"),
    ),

    # ----- Meta Llama (Bedrock pricing as canonical) -----------------------
    Model(
        id="llama-3.1-405b", name="Llama 3.1 405B Instruct",
        provider="Meta", tier="frontier",
        context_window=128_000, input_per_m=5.32, output_per_m=16.00,
        batch_discount=0.50,
        available_via=("AWS Bedrock", "GCP Vertex AI", "Together", "Fireworks"),
    ),
    Model(
        id="llama-3.3-70b", name="Llama 3.3 70B Instruct",
        provider="Meta", tier="efficient",
        context_window=128_000, input_per_m=0.72, output_per_m=0.72,
        batch_discount=0.50,
        available_via=("AWS Bedrock", "GCP Vertex AI", "Together", "Fireworks"),
        notes="Symmetric input/output pricing on most hosts. Open weights.",
    ),
    Model(
        id="llama-3.1-8b", name="Llama 3.1 8B Instruct",
        provider="Meta", tier="lite",
        context_window=128_000, input_per_m=0.22, output_per_m=0.22,
        batch_discount=0.50,
        available_via=("AWS Bedrock", "GCP Vertex AI", "Together", "Fireworks"),
    ),

    # ----- Mistral ---------------------------------------------------------
    Model(
        id="mistral-large-2", name="Mistral Large 2",
        provider="Mistral", tier="flagship",
        context_window=128_000, input_per_m=2.00, output_per_m=6.00,
        batch_discount=0.50,
        available_via=("Mistral API", "AWS Bedrock", "Azure AI"),
    ),
    Model(
        id="mistral-medium-3", name="Mistral Medium 3",
        provider="Mistral", tier="efficient",
        context_window=128_000, input_per_m=0.40, output_per_m=2.00,
        batch_discount=0.50,
        available_via=("Mistral API",),
    ),
    Model(
        id="mistral-small-3", name="Mistral Small 3",
        provider="Mistral", tier="lite",
        context_window=32_000, input_per_m=0.10, output_per_m=0.30,
        batch_discount=0.50,
        available_via=("Mistral API",),
    ),
    Model(
        id="codestral-2", name="Codestral 2",
        provider="Mistral", tier="efficient",
        context_window=256_000, input_per_m=0.20, output_per_m=0.60,
        available_via=("Mistral API",),
        notes="Optimised for code completion / autocomplete.",
    ),

    # ----- DeepSeek --------------------------------------------------------
    Model(
        id="deepseek-v3", name="DeepSeek-V3",
        provider="DeepSeek", tier="lite",
        context_window=64_000, input_per_m=0.27, output_per_m=1.10,
        cache_read_mult=0.10, batch_discount=0.50,
        available_via=("DeepSeek API", "Together", "Fireworks"),
        notes="Mixture-of-Experts, very low cost. Cache hits ≈ 10% of input price.",
    ),
    Model(
        id="deepseek-r1", name="DeepSeek-R1",
        provider="DeepSeek", tier="frontier",
        context_window=64_000, input_per_m=0.55, output_per_m=2.19,
        cache_read_mult=0.10, batch_discount=0.50,
        available_via=("DeepSeek API", "Together", "Fireworks"),
        notes="Open-weight reasoning model — 20× cheaper than o1 at comparable benchmarks.",
    ),

    # ----- xAI -------------------------------------------------------------
    Model(
        id="grok-4", name="Grok 4",
        provider="xAI", tier="frontier",
        context_window=256_000, input_per_m=5.00, output_per_m=15.00,
        available_via=("xAI API",),
        notes="Approximate published pricing; refresh before quoting to clients.",
    ),
    Model(
        id="grok-3", name="Grok 3",
        provider="xAI", tier="flagship",
        context_window=131_000, input_per_m=3.00, output_per_m=15.00,
        available_via=("xAI API",),
    ),

    # ----- Cohere ----------------------------------------------------------
    Model(
        id="command-r-plus", name="Command R+",
        provider="Cohere", tier="flagship",
        context_window=128_000, input_per_m=2.50, output_per_m=10.00,
        available_via=("Cohere API", "AWS Bedrock"),
    ),
    Model(
        id="command-r", name="Command R",
        provider="Cohere", tier="efficient",
        context_window=128_000, input_per_m=0.15, output_per_m=0.60,
        available_via=("Cohere API", "AWS Bedrock"),
    ),
]


def by_id(model_id: str) -> Optional[Model]:
    return next((m for m in MODELS if m.id == model_id), None)


# ---------------------------------------------------------------------------
# CALCULATOR
# ---------------------------------------------------------------------------

@dataclass
class Scenario:
    """One pricing scenario for a single model."""
    input_tokens_per_request: int
    output_tokens_per_request: int
    requests_per_month: int
    cached_input_pct: float = 0.0   # 0..100 — share of input that's cache HITs
    use_batch: bool = False


@dataclass
class CostBreakdown:
    model_id: str
    model_name: str
    provider: str
    tier: str
    input_cost: float
    output_cost: float
    cache_savings: float
    batch_savings: float
    monthly_cost: float
    monthly_cost_naive: float    # cost without any optimization
    notes: list[str]


def cost_for(model: Model, s: Scenario) -> CostBreakdown:
    """Compute monthly cost for one model under the given scenario."""
    requests = max(0, s.requests_per_month)
    in_tokens_total = s.input_tokens_per_request * requests
    out_tokens_total = s.output_tokens_per_request * requests
    notes: list[str] = []

    # naive baseline (no caching, no batch)
    naive_input = (in_tokens_total / 1_000_000) * model.input_per_m
    naive_output = (out_tokens_total / 1_000_000) * model.output_per_m
    naive = naive_input + naive_output

    # caching split (input only)
    cached_pct = max(0.0, min(100.0, s.cached_input_pct)) / 100.0
    if cached_pct > 0 and model.cache_read_mult is None:
        notes.append(f"{model.name} does not support prompt caching — cached % ignored.")
        cached_pct = 0.0

    cached_in_tokens = in_tokens_total * cached_pct
    fresh_in_tokens = in_tokens_total - cached_in_tokens
    cached_in_cost = (cached_in_tokens / 1_000_000) * model.input_per_m * (model.cache_read_mult or 1.0)
    fresh_in_cost = (fresh_in_tokens / 1_000_000) * model.input_per_m

    input_cost = cached_in_cost + fresh_in_cost
    output_cost = naive_output

    # one-time cache write premium (amortise over month — assume 1 write per
    # unique prompt; treat cached_pct as roughly the share that's reusable)
    if cached_pct > 0 and model.cache_write_mult and model.cache_write_mult > 1.0:
        # tiny premium — typically rounds to <1% of monthly bill at scale
        write_premium = (cached_in_tokens / 1_000_000) * model.input_per_m * (model.cache_write_mult - 1.0) * 0.05
        input_cost += write_premium

    cache_savings = (naive_input - input_cost) if cached_pct > 0 else 0.0

    # batch discount (applies to both rates)
    batch_savings = 0.0
    if s.use_batch:
        if model.batch_discount is None:
            notes.append(f"{model.name} has no batch API — batch discount ignored.")
        else:
            batched_total = (input_cost + output_cost) * (1.0 - model.batch_discount)
            batch_savings = (input_cost + output_cost) - batched_total
            input_cost *= (1.0 - model.batch_discount)
            output_cost *= (1.0 - model.batch_discount)

    monthly_cost = input_cost + output_cost

    return CostBreakdown(
        model_id=model.id,
        model_name=model.name,
        provider=model.provider,
        tier=model.tier,
        input_cost=input_cost,
        output_cost=output_cost,
        cache_savings=cache_savings,
        batch_savings=batch_savings,
        monthly_cost=monthly_cost,
        monthly_cost_naive=naive,
        notes=notes,
    )


def alternatives(model: Model, s: Scenario, *, expand_to_lower_tier: bool = True) -> list[CostBreakdown]:
    """
    Return a ranked list of CostBreakdown for the model itself plus relevant
    alternatives. Includes models in the same tier, and (optionally) the
    next tier down to surface 'good-enough cheaper' options.
    """
    TIER_ORDER = ["frontier", "flagship", "efficient", "lite", "embedding"]
    tier_idx = TIER_ORDER.index(model.tier) if model.tier in TIER_ORDER else 0
    eligible_tiers = {model.tier}
    if expand_to_lower_tier and tier_idx + 1 < len(TIER_ORDER):
        eligible_tiers.add(TIER_ORDER[tier_idx + 1])

    if model.tier == "embedding":
        # embedding-only comparison
        eligible = [m for m in MODELS if m.tier == "embedding"]
    else:
        eligible = [m for m in MODELS if m.tier in eligible_tiers and m.tier != "embedding"]

    results = [cost_for(m, s) for m in eligible]
    results.sort(key=lambda c: c.monthly_cost)
    return results


def models_for_dropdown() -> list[dict]:
    """Group models for use in a select element — by provider then tier."""
    grouped: dict[str, list[dict]] = {}
    for m in MODELS:
        grouped.setdefault(m.provider, []).append(m.to_dict())
    # sort each provider by tier order
    TIER_RANK = {"frontier": 0, "flagship": 1, "efficient": 2, "lite": 3, "embedding": 4}
    for prov in grouped:
        grouped[prov].sort(key=lambda d: (TIER_RANK.get(d["tier"], 9), d["name"]))
    return [{"provider": p, "models": grouped[p]} for p in sorted(grouped)]
