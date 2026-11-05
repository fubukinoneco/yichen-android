"""Version-bound Android wait policy; the original scheduler still owns runs."""
from __future__ import annotations

import time
from types import MethodType

from core.beichen_hub.coordinator import RunCoordinator
from core.beichen_hub.runtime_config import BEICHEN_LOGICAL_RUN_CONCURRENCY_LIMIT
from mobile_formal_scheduling import MobileFormalRunCoordinator


class MobileCoordinatorWaitConfig:
    def __init__(self, coordinator, original):
        self._coordinator = coordinator
        self._original = original

    def __getattr__(self, name):
        return getattr(self._original, name)

    @property
    def coordinator_interval_seconds(self):
        coordinator = self._coordinator
        # This property is consumed only inside the original condition lock.
        if not coordinator._effects_active or coordinator._personality_switching:
            return None
        if len(coordinator._active_runs) >= BEICHEN_LOGICAL_RUN_CONCURRENCY_LIMIT:
            return None
        deadlines = [queue[0].not_before_monotonic
                     for key, queue in coordinator._queues.items()
                     if queue and key not in coordinator._active_sessions
                     and not (isinstance(coordinator, MobileFormalRunCoordinator)
                              and coordinator._queued_parent_waits_for_formal_child_locked(key))]
        if not deadlines:
            return None
        return max(0.0, min(deadlines) - time.monotonic())


def install_mobile_coordinator_wait(runtime, *, settled=None):
    coordinator = runtime._coordinator
    if type(coordinator) not in {RunCoordinator, MobileFormalRunCoordinator} or BEICHEN_LOGICAL_RUN_CONCURRENCY_LIMIT != 1:
        raise RuntimeError("mobile.coordinator.wait_contract_changed")
    with coordinator._condition:
        if not isinstance(coordinator._config, MobileCoordinatorWaitConfig):
            coordinator._config = MobileCoordinatorWaitConfig(coordinator, coordinator._config)
        coordinator._condition.notify_all()
    if settled is not None:
        original = coordinator._work_finished

        def work_finished(self, work, future):
            try:
                original(work, future)
            finally:
                settled()

        coordinator._work_finished = MethodType(work_finished, coordinator)
