"""Run one application worker. The image supervisor owns restart and rollback."""
import argparse
from importlib import import_module

from . import common

WORKERS = {'web': 'api', 'recorder': 'record', 'motion': 'motion', 'storage': 'storage'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('role', choices=WORKERS)
    args = parser.parse_args()
    try:
        worker = import_module('.' + WORKERS[args.role], package=__package__)
        worker.main()
    finally:
        common.close_db()


if __name__ == '__main__':
    main()
