"""Map the packaged NumPy modules into their normal package namespaces."""
from importlib.util import spec_from_file_location
from pathlib import Path
import sys


class Extensions:
    def __init__(self, root):
        self.files = {p.name[4:-3]: p for p in root.glob('ext.numpy.*.so')}

    def find_spec(self, fullname, path=None, target=None):
        library = self.files.get(fullname)
        if library:
            return spec_from_file_location(fullname, library)


def install():
    sys.meta_path.insert(0, Extensions(Path(sys.executable).parent.parent / 'Frameworks'))
