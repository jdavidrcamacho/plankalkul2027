"""Optional per-execution budgets shared across plan calls."""

from dataclasses import dataclass, fields

from .errors import ExecutionError


@dataclass(frozen=True)
class ExecutionLimits:
    """Bound execution work, array slots, integers, calls and display text."""

    steps: int | None = None
    array_elements: int | None = None
    integer_bits: int | None = None
    call_depth: int | None = None
    output_chars: int | None = None
    collection_elements: int | None = None
    string_chars: int | None = None
    allocation_units: int | None = None

    def __post_init__(self) -> None:
        """Reject invalid budgets before executing any code."""
        for field in fields(self):
            value = getattr(self, field.name)
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError(f"{field.name} must be a non-negative integer")


@dataclass
class Budget:
    """Track cumulative work within a single host invocation."""

    limits: ExecutionLimits
    steps: int = 0
    array_elements: int = 0
    output_chars: int = 0
    allocation_units: int = 0

    def allocate(self, resource: str, amount: int) -> None:
        """Reserve logical result slots or characters before construction."""
        if resource == "array_elements":
            self.consume(resource, amount)
        else:
            self.check(resource, amount)
        self.consume("allocation_units", amount)

    def product(self, left: int, right: int) -> None:
        """Reject a definitely oversized product before multiplying."""
        if left and right:
            self.check("integer_bits", left.bit_length() + right.bit_length() - 1)

    def check(self, name: str, amount: int) -> None:
        """Reject a limit violation before the corresponding operation."""
        limit = getattr(self.limits, name)
        if limit is not None and amount > limit:
            raise ExecutionError(f"{name} limit exceeded")

    def consume(self, name: str, amount: int = 1) -> None:
        """Charge a cumulative resource."""
        total = getattr(self, name) + amount
        self.check(name, total)
        setattr(self, name, total)
