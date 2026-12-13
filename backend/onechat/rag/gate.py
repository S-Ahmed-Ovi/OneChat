"""Pre-LLM confidence gate (Phase 0, Appendix A.3).

    pass if   cos1 ≥ τ_high
         or  (cos1 ≥ τ_low and (lex ≥ 0.5 or ent))
         or  (cos1 ≥ τ_low and scope and lex ≥ 0.25)
    else → the tenant's localised fallback, no LLM call

Inputs are raw evidence only: best kNN cosine, lexical coverage, entity agreement, glossary scope. Never RRF.
Thresholds depend on the embedding model (cosine distributions differ a lot between models), so they live on the
embedding profile and are set by ``calibrate()`` on the gold set: maximise out-of-domain refusals subject to at
most 2 % false refusals of in-domain questions. Until a profile is calibrated, ``UNCALIBRATED`` applies and the
playground says so.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .retrieve import Evidence


@dataclass(frozen=True)
class GateConfig:
    tau_low: float
    tau_high: float
    lex_min: float = 0.5
    lex_scope: float = 0.25
    calibrated: bool = False


# Conservative starting point for an uncalibrated profile: lets through anything with real lexical support and
# refuses only when both vector and lexical evidence are weak. Replace with calibrated values per profile.
UNCALIBRATED = GateConfig(tau_low=0.30, tau_high=0.80, calibrated=False)


@dataclass(frozen=True)
class GateDecision:
    decision: Literal["pass", "refuse"]
    rule: str
    margin: float
    config: GateConfig

    def debug(self, ev: Evidence) -> dict:
        return {**ev.debug(), "tau_low": self.config.tau_low, "tau_high": self.config.tau_high,
                "calibrated": self.config.calibrated, "decision": self.decision, "rule": self.rule,
                "margin": round(self.margin, 4)}


def decide(ev: Evidence, cfg: GateConfig) -> GateDecision:
    if ev.cos1 >= cfg.tau_high:
        return GateDecision("pass", "cos_high", ev.cos1 - cfg.tau_high, cfg)
    if ev.cos1 >= cfg.tau_low and (ev.lex >= cfg.lex_min or ev.ent):
        return GateDecision("pass", "cos_low+lex" if ev.lex >= cfg.lex_min else "cos_low+entity", ev.cos1 - cfg.tau_low, cfg)
    if ev.cos1 >= cfg.tau_low and ev.scope and ev.lex >= cfg.lex_scope:
        return GateDecision("pass", "cos_low+scope", ev.cos1 - cfg.tau_low, cfg)
    return GateDecision("refuse", "below_thresholds", ev.cos1 - cfg.tau_low, cfg)


@dataclass(frozen=True)
class Calibration:
    config: GateConfig
    ood_refusal: float
    false_refusal: float
    n_in: int
    n_out: int


def calibrate(samples: list[tuple[Evidence, bool]], *, max_false_refusal: float = 0.02,
              grid: tuple[float, ...] | None = None) -> Calibration:
    """``samples`` = (evidence, is_in_domain). Grid search over τ_low ≤ τ_high.

    Among settings with false refusal ≤ the cap, pick the highest out-of-domain refusal; ties go to the lowest
    false refusal, then the highest τ_low (more conservative passes). If nothing meets the cap, the setting with
    the lowest false refusal is returned and the caller must report that the cap was not met.
    """
    grid = grid or tuple(round(x * 0.01, 2) for x in range(0, 101))
    ins = [e for e, d in samples if d]
    outs = [e for e, d in samples if not d]
    best: tuple[tuple, Calibration] | None = None
    fallback: tuple[tuple, Calibration] | None = None
    for lo in grid:
        for hi in grid:
            if hi < lo:
                continue
            cfg = GateConfig(lo, hi, calibrated=True)
            fr = sum(decide(e, cfg).decision == "refuse" for e in ins) / len(ins) if ins else 0.0
            orr = sum(decide(e, cfg).decision == "refuse" for e in outs) / len(outs) if outs else 0.0
            cal = Calibration(cfg, orr, fr, len(ins), len(outs))
            if fr <= max_false_refusal:
                key = (orr, -fr, lo, -hi)
                if best is None or key > best[0]:
                    best = (key, cal)
            fkey = (-fr, orr, lo)
            if fallback is None or fkey > fallback[0]:
                fallback = (fkey, cal)
    assert fallback is not None
    return (best or fallback)[1]
