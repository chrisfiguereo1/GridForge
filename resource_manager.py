import threading
import uuid
from typing import Mapping, Optional

from observability import log_event


GPU_INVENTORY = {"a100": 8, "h100": 4}
ANY_GPU_TYPE = "any"


class ResourceManagerError(RuntimeError):
    """Base error for GPU resource operations."""


class InsufficientResources(ResourceManagerError):
    """Raised when an allocation cannot be satisfied."""


class AllocationNotFound(ResourceManagerError):
    """Raised when an allocation is missing or was already released."""


class ResourceManager:
    def __init__(self, inventory: Optional[Mapping[str, int]] = None):
        configured_inventory = inventory or GPU_INVENTORY
        self._capacity = dict(configured_inventory)
        self._available = dict(configured_inventory)
        self._allocations: dict[str, tuple[str, int]] = {}
        self._lock = threading.Lock()

    def check_availability(self, gpu_type: str, gpus: int) -> bool:
        if gpus < 1:
            return False
        with self._lock:
            if gpu_type == ANY_GPU_TYPE:
                return any(available >= gpus for available in self._available.values())
            if gpu_type not in self._capacity:
                return False
            return self._available[gpu_type] >= gpus

    def allocate_resources(
        self, gpu_type: str, gpus: int, job_id: Optional[str] = None
    ) -> str:
        if gpu_type != ANY_GPU_TYPE and gpu_type not in self._capacity:
            raise ValueError(f"unknown GPU type: {gpu_type}")
        if gpus < 1:
            raise ValueError("GPU count must be at least 1")

        with self._lock:
            allocated_gpu_type = gpu_type
            if gpu_type == ANY_GPU_TYPE:
                allocated_gpu_type = next(
                    (
                        configured_gpu_type
                        for configured_gpu_type, available in self._available.items()
                        if available >= gpus
                    ),
                    None,
                )
                if allocated_gpu_type is None:
                    raise InsufficientResources(
                        f"not enough GPUs for allocation of {gpus}"
                    )

            if self._available[allocated_gpu_type] < gpus:
                raise InsufficientResources(
                    f"not enough {allocated_gpu_type} GPUs for allocation of {gpus}"
                )

            allocation_id = uuid.uuid4().hex[:12]
            self._available[allocated_gpu_type] -= gpus
            self._allocations[allocation_id] = (allocated_gpu_type, gpus)
            log_event(
                "gpu_allocated",
                "GPU resources allocated",
                allocation_id=allocation_id,
                gpu_type=allocated_gpu_type,
                gpus=gpus,
                job_id=job_id,
            )
            return allocation_id

    def release_resources(
        self, allocation_id: str, job_id: Optional[str] = None
    ) -> None:
        with self._lock:
            allocation = self._allocations.pop(allocation_id, None)
            if allocation is None:
                raise AllocationNotFound(f"allocation not found: {allocation_id}")

            gpu_type, gpus = allocation
            self._available[gpu_type] += gpus
            log_event(
                "gpu_released",
                "GPU resources released",
                allocation_id=allocation_id,
                gpu_type=gpu_type,
                gpus=gpus,
                job_id=job_id,
            )

    def utilization(self) -> dict[str, dict[str, int]]:
        with self._lock:
            return {
                gpu_type: {
                    "capacity": capacity,
                    "available": self._available[gpu_type],
                    "allocated": capacity - self._available[gpu_type],
                }
                for gpu_type, capacity in self._capacity.items()
            }


DEFAULT_MANAGER = ResourceManager()


def check_availability(gpu_type: str, gpus: int) -> bool:
    return DEFAULT_MANAGER.check_availability(gpu_type, gpus)


def allocate_resources(gpu_type: str, gpus: int) -> str:
    return DEFAULT_MANAGER.allocate_resources(gpu_type, gpus)


def release_resources(allocation_id: str) -> None:
    DEFAULT_MANAGER.release_resources(allocation_id)
