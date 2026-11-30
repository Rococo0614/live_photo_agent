"""Model-optional web runtime contracts.

The legacy Python agent remains available while this package takes ownership of
readiness, server-side sessions and host facts one bounded slice at a time.
"""

from .readiness import ComponentReadiness, ComponentStatus, ReadinessSnapshot, probe_readiness
from .model_identity import SharedPlannerIdentity, shared_planner_identity
from .mobile_tool_stubs import MobileSdkNullExecutor, MobileSdkStubResult, MobileSdkToolSpec
from .sessions import (
    InvalidSessionState,
    SessionNotFound,
    SessionRevisionConflict,
    WebSessionState,
    WebSessionStore,
    WebTaskStatus,
)

__all__ = [
    "ComponentReadiness",
    "ComponentStatus",
    "InvalidSessionState",
    "MobileSdkNullExecutor",
    "MobileSdkStubResult",
    "MobileSdkToolSpec",
    "ReadinessSnapshot",
    "SessionNotFound",
    "SessionRevisionConflict",
    "SharedPlannerIdentity",
    "WebSessionState",
    "WebSessionStore",
    "WebTaskStatus",
    "probe_readiness",
    "shared_planner_identity",
]
