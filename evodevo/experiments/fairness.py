"""Explicit enforcement of the fairness protocol (roadmap Part 4).

assert_comparable() must be called at the start of any run that puts two
arms (encodings) side by side, so that a difference in results can only be
attributed to the encoding, never to an accidental asymmetry in the shared
pipeline. It permits differences ONLY in `encoder`, `seed`, and
encoder-specific hyperparameters (which live outside ExperimentConfig
entirely -- they belong to the Encoder instance, not the run config).
"""
from __future__ import annotations

from evodevo.core.config import SHARED_BASE_KEYS, ExperimentConfig
from evodevo.evolution.samplers import SAMPLER_ARMS, normalize_sampler, registered_sampler_problems

# Fields that must be identical across both arms of a comparison. Everything
# NOT in this list (currently just `encoder` and `seed`) is allowed to differ.
#
# Built from evodevo.core.config.SHARED_BASE_KEYS (the same single source of
# truth configs/shared/base.yaml and ExperimentConfig.from_base_and_override
# use) plus `task`, which is not itself a shared-base key (different config
# files legitimately target different tasks) but must still match for any
# *specific* pairwise comparison to be a valid head-to-head. This makes
# assert_comparable() a second, run-time line of defence rather than a
# separately maintained list that could drift from the load-time mechanism.
_REQUIRED_EQUAL_FIELDS = ("task",) + tuple(sorted(SHARED_BASE_KEYS))


class FairnessViolation(AssertionError):
    pass


def _implied_arm(config) -> str:
    """The arm a config stands for when the caller names none: a config with a
    sampler block claims the sampler arm built on its encoder (direct -> direct_v)."""
    if getattr(config, "sampler", None) is None:
        return config.encoder
    return next((arm for arm, entry in SAMPLER_ARMS.items() if entry["encoder"] == config.encoder),
                config.encoder)


def _sampler_violations(config_a, config_b, arm_a, arm_b) -> list:
    """Amendment 3: the one extra difference allowed between arms is the
    registered sampler block of a registered sampler arm (direct_v)."""
    sampler_a, sampler_b = getattr(config_a, "sampler", None), getattr(config_b, "sampler", None)
    if sampler_a is None and sampler_b is None and arm_a not in SAMPLER_ARMS and arm_b not in SAMPLER_ARMS:
        return []
    violations = []
    for config, arm in ((config_a, arm_a), (config_b, arm_b)):
        arm = arm if arm is not None else _implied_arm(config)
        violations += [f"sampler: {problem}" for problem in registered_sampler_problems(arm, config.sampler)]
        if arm in SAMPLER_ARMS and config.encoder != SAMPLER_ARMS[arm]["encoder"]:
            violations.append(f"encoder: {arm} is built on {SAMPLER_ARMS[arm]['encoder']!r}, "
                              f"config has {config.encoder!r}")
    if sampler_a is not None and sampler_b is not None and not violations:
        if normalize_sampler(sampler_a) != normalize_sampler(sampler_b):
            violations.append(f"sampler: {sampler_a!r} != {sampler_b!r}")
    return violations


def assert_sampler_arm_kwargs(arm: str, kwargs: dict, base_kwargs: dict) -> None:
    """A sampler arm uses its base encoder unchanged: every resolved encoder
    kwarg (mutation rate, material distribution, factors) must equal the base
    arm's (direct_v vs direct)."""
    keys = sorted(set(kwargs) | set(base_kwargs))
    differing = [f"{key}: {kwargs.get(key)!r} != {base_kwargs.get(key)!r}" for key in keys
                 if kwargs.get(key) != base_kwargs.get(key)]
    if differing:
        raise FairnessViolation(f"{arm} must use its base encoder's settings unchanged; encoder kwargs "
                                "differ:\n  " + "\n  ".join(differing))


def assert_comparable(config_a: ExperimentConfig, config_b: ExperimentConfig,
                      arm_a: str | None = None, arm_b: str | None = None) -> None:
    """Raise FairnessViolation if config_a and config_b are not eligible to be
    compared under the project's fairness protocol.

    Amendment 3: ``sampler`` may differ only as the registered sampler block
    of a registered sampler arm (direct_v); ``arm_a``/``arm_b`` name the arms
    (when omitted, a config with a sampler block claims the sampler arm of its
    encoder). Without any sampler block this is exactly the earlier check."""
    violations = []

    for field in _REQUIRED_EQUAL_FIELDS:
        value_a = getattr(config_a, field)
        value_b = getattr(config_b, field)
        if field == "grid_shape":
            value_a, value_b = tuple(value_a), tuple(value_b)
        if value_a != value_b:
            violations.append(f"{field}: {value_a!r} != {value_b!r}")
    # Amendment 3 (I4): grid_size is not a shared-base key (it is absent from
    # every legacy config), but arms must agree on it; None == None for every
    # earlier config, so this adds nothing there.
    grid_a, grid_b = getattr(config_a, "grid_size", None), getattr(config_b, "grid_size", None)
    if grid_a != grid_b:
        violations.append(f"grid_size: {grid_a!r} != {grid_b!r}")
    violations += _sampler_violations(config_a, config_b, arm_a, arm_b)

    if violations:
        raise FairnessViolation(
            "configs are not comparable under the fairness protocol; only `encoder`, `seed`, "
            "and encoder-specific hyperparameters may differ. Violations:\n  "
            + "\n  ".join(violations)
        )


def assert_identical_policy(policies: dict) -> None:
    """Raise FairnessViolation unless every arm's resolved invalid-genome/
    cache-charging/budget-counter policy (evodevo.evolution.ea.
    resolved_policy_for(), one dict per arm) is byte-identical.

    `policies` is {arm_label: resolved_policy_dict}. This is the run-start
    assertion the budget-accounting prompt asks for, made explicit and
    testable at the benchmark level (where every arm's config is already
    resolved and comparable) rather than only implicitly true because
    run_ea() happens to be the same function for every arm."""
    if len(policies) < 2:
        return
    items = list(policies.items())
    reference_label, reference_policy = items[0]
    violations = []
    for label, policy in items[1:]:
        if policy != reference_policy:
            violations.append(f"{label} != {reference_label}: {policy!r} vs {reference_policy!r}")
    if violations:
        raise FairnessViolation(
            "invalid-genome/cache-charging/budget-counter policy is not identical across arms "
            "(evodevo.evolution.ea.resolved_policy_for()). Violations:\n  " + "\n  ".join(violations)
        )
