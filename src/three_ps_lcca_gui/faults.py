"""Numbered faults of the 3psLCCA app (TPS); the engine has its own (SCE,
core/safechunk_engine.FaultCode).

    raise AppError(AppFault.CATALOG_MISSING, path=path)

The message reads "TPS-E101: <message>". Tests and callers check the number
(error.fault is AppFault.CATALOG_MISSING), never the text, which may change.
"""

from enum import StrEnum, unique


@unique
class AppFault(StrEnum):
    """Every app fault: its number and its message template. TPS (the 3psLCCA
    app), then E = error or W = warning; the hundreds give the area. A number is
    never reused or changed.
        1xx files installed with the app"""

    def __new__(cls, number: str, template: str):
        obj = str.__new__(cls, number)
        obj._value_ = number
        obj.template = template
        return obj

    # 1xx files installed with the app (read only: never written, so an
    # all-users install, where the app folder is read-only, works)
    CATALOG_MISSING = ("TPS-E101",
        "The material catalog {path} is missing. Reinstall 3psLCCA.")
    CATALOG_OUTDATED = ("TPS-E102",
        "The material catalog {path} is version {found}; this version of 3psLCCA "
        "needs version {needed}. Reinstall 3psLCCA.")


class AppError(RuntimeError):
    """An app fault raised as an error: str() is "TPS-E101: <message>"."""

    def __init__(self, fault: AppFault, **data):
        self.fault = fault
        self.data = data
        super().__init__(f"{fault.value}: {fault.template.format(**data)}")
