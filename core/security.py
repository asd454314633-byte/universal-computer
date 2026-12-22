"""Security model: action risk classification and confirmation policy.

The core DECLARES the risk level of every action. Hosts inject confirmation
through `confirm_callback`. High-risk (DESTRUCTIVE) actions fail closed:
missing confirmation, a refused callback, or a callback error all deny the
action. Core never presents host-specific confirmation UI.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class RiskLevel(str, Enum):
    READ = "READ"                    # browse / read text / screenshot / inspect
    WRITE = "WRITE"                  # type text, fill forms, upload, save files
    DESTRUCTIVE = "DESTRUCTIVE"      # delete, overwrite, pay, irreversible submit,
                                     # modify system, send external messages


# Higher number = more privileged / more dangerous.
RISK_RANK: dict[RiskLevel, int] = {
    RiskLevel.READ: 0,
    RiskLevel.WRITE: 1,
    RiskLevel.DESTRUCTIVE: 2,
}


# action name -> risk level. Providers must register their actions here.
RISK_MAP: dict[str, RiskLevel] = {
    # browser
    "open": RiskLevel.READ,
    "read_text": RiskLevel.READ,
    "snapshot": RiskLevel.READ,
    "screenshot": RiskLevel.READ,
    "list_tabs": RiskLevel.READ,
    "switch_tab": RiskLevel.READ,
    "fill": RiskLevel.WRITE,
    "upload": RiskLevel.WRITE,
    "download": RiskLevel.WRITE,
    "click": RiskLevel.WRITE,          # generic click; caller may raise risk
    # windows
    "list_windows": RiskLevel.READ,
    "read_tree": RiskLevel.READ,
    "get_value": RiskLevel.READ,
    "find_control": RiskLevel.READ,
    "focus": RiskLevel.READ,
    "set_text": RiskLevel.WRITE,
    "invoke": RiskLevel.WRITE,
    "type_text": RiskLevel.WRITE,
    # explicitly destructive
    "delete": RiskLevel.DESTRUCTIVE,
    "overwrite": RiskLevel.DESTRUCTIVE,
    "pay": RiskLevel.DESTRUCTIVE,
    "submit_irreversible": RiskLevel.DESTRUCTIVE,
    "send_external": RiskLevel.DESTRUCTIVE,
    "kill_process": RiskLevel.DESTRUCTIVE,
}


@dataclass
class RiskDecision:
    action: str
    level: RiskLevel
    requires_confirmation: bool


def _parse_level(value: str | RiskLevel | None) -> RiskLevel | None:
    if value is None:
        return None
    if isinstance(value, RiskLevel):
        return value
    if not isinstance(value, str):
        return None
    key = value.strip().upper()
    if key in RiskLevel.__members__:
        return RiskLevel(key)
    return None


def classified_level(action: str) -> RiskLevel:
    """Risk implied by the action name alone. Unknown actions default to WRITE."""
    return RISK_MAP.get(action, RiskLevel.WRITE)


def classify(action: str, override: str | None = None) -> RiskDecision:
    """Declare risk for an action.

    `override` may raise the classified level (for example a click that
    submits a payment). It cannot lower risk below the action's classification.
    """
    base = classified_level(action)
    requested = _parse_level(override)
    if requested is not None and RISK_RANK[requested] > RISK_RANK[base]:
        level = requested
    else:
        level = base
    return RiskDecision(
        action,
        level,
        level in (RiskLevel.WRITE, RiskLevel.DESTRUCTIVE),
    )


def is_high_risk(decision: RiskDecision) -> bool:
    """DESTRUCTIVE / irreversible actions require fail-closed confirmation."""
    return decision.level == RiskLevel.DESTRUCTIVE
