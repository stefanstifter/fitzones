"""Turn Garmin FIT activity files into one structured JSON file per activity."""

__version__ = "2.0.0"

# Raised when a field is renamed, removed or changes meaning.
SCHEMA_VERSION = 1

# Raised when any computed number could change for the same FIT file.
COMPUTE_VERSION = 1

GENERATOR = f"fitzones {__version__}"
