"""What every Romdex retriever plugin shares: the retrieval contract's models, fetch jobs, the staging volume, and the
HTTP API around them. See README.md."""

from .app import Retriever
from .contract import (CONTRACT_VERSION, Candidate, FetchRequest, HealthRequest, ListRequest, SearchRequest, Target,
                       TargetAddOn, TargetDump, TargetFile, TargetGame, TargetPlatform, TargetRelease, dump, error,
                       message)
from .jobs import Cancelled, Job, Jobs, Work
from .staging import dump_folder, env, fetched, safe_name, share, staging_directory, staging_path

__version__ = "0.1.0"

__all__ = [
    "CONTRACT_VERSION", "Candidate", "Cancelled", "FetchRequest", "HealthRequest", "Job", "Jobs", "ListRequest",
    "Retriever", "SearchRequest", "Target", "TargetAddOn", "TargetDump", "TargetFile", "TargetGame", "TargetPlatform",
    "TargetRelease", "Work", "dump", "dump_folder", "env", "error", "fetched", "message", "safe_name", "share",
    "staging_directory", "staging_path",
]
