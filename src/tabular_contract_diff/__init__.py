"""Compare versioned tabular data contracts."""
from .core import Change, ContractError, compare, load_contract, snapshot_sqlite

__all__ = ["Change", "ContractError", "compare", "load_contract", "snapshot_sqlite"]
__version__ = "0.1.0"
