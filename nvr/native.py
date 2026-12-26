"""Mac-only capabilities. A normal interpreter does not provide these hooks."""
from pathlib import Path
import sys

BUNDLED = sys.platform == 'darwin' and 'veoveo_native' in sys.builtin_module_names


def executable(name):
    if not BUNDLED or name not in {'ffmpeg', 'ffprobe', 'mediamtx', 'llama-mtmd-cli'}:
        raise ValueError('unavailable')
    return str(Path(sys.executable).parent / name)


def counters():
    import veoveo_native
    try:
        total, idle, physical, available, pressure = veoveo_native.statistics()
    except OSError:
        # Do not schedule new inference if the memory budget is unknown.
        return (0, 0), None, None, 0
    return (total, idle), physical, physical - available, available if pressure <= 1 else 0
