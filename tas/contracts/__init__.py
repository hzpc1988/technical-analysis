"""契约层：技能所有对外对象的唯一定义处。

上层代码只应从 ``tas.contracts`` 取对象；**不允许**自己另造一套 dict 结构当契约。
"""
from __future__ import annotations

from .capabilities import (
    BarProvider,
    Capability,
    CapitalFlowProvider,
    CapitalFlowSnapshot,
    FundamentalProvider,
    FundamentalSnapshot,
    FundProfile,
    FundProfileProvider,
    IndexMembership,
    IndexMembersProvider,
    Provider,
    ProviderHubProtocol,
)
from .core import (
    BAR_COLUMNS,
    LEVELS,
    OPTIONAL_BAR_COLUMNS,
    BarFrame,
    Direction,
    GroupSet,
    Instrument,
    InstrumentKind,
    Level,
    Market,
    direction_text,
)
from .errors import (
    CapabilityNotAvailable,
    ContractError,
    DataError,
    IntegrityError,
    SpecError,
    TASError,
)
from .interop import (
    dump,
    dumps,
    load,
    sha256_file,
    sha256_json,
    sha256_text,
    to_jsonable,
    write_bundle,
)
from .registry import Registry
from .results import (
    Candidate,
    DimensionResult,
    DimensionStatus,
    LevelReading,
    RunManifest,
    ScreenResult,
    SegmentPower,
    Signal,
    StrengthProfile,
    StrengthReading,
    code_fingerprint,
    new_run_id,
)

__all__ = [
    # core
    "BAR_COLUMNS",
    "OPTIONAL_BAR_COLUMNS",
    "LEVELS",
    "Market",
    "InstrumentKind",
    "Instrument",
    "BarFrame",
    "Direction",
    "direction_text",
    "Level",
    "GroupSet",
    # errors
    "TASError",
    "ContractError",
    "CapabilityNotAvailable",
    "SpecError",
    "DataError",
    "IntegrityError",
    # interop
    "to_jsonable",
    "dumps",
    "dump",
    "load",
    "sha256_text",
    "sha256_file",
    "sha256_json",
    "write_bundle",
    # registry
    "Registry",
    # results
    "DimensionStatus",
    "LevelReading",
    "SegmentPower",
    "StrengthReading",
    "StrengthProfile",
    "Signal",
    "DimensionResult",
    "Candidate",
    "ScreenResult",
    "RunManifest",
    "new_run_id",
    "code_fingerprint",
    # capabilities
    "Capability",
    "FundamentalSnapshot",
    "CapitalFlowSnapshot",
    "FundProfile",
    "IndexMembership",
    "Provider",
    "BarProvider",
    "FundamentalProvider",
    "CapitalFlowProvider",
    "FundProfileProvider",
    "IndexMembersProvider",
    "ProviderHubProtocol",
]
