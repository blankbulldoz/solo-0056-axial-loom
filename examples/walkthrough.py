from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory

from .connection import endpoint
from .migration import migration
from .workflows import CHECKS, resume


def main():
    parser = ArgumentParser(description="通过 HTTP 核验轴谱的生产工作流")
    parser.add_argument("workflow", choices=["all", *CHECKS, "migration", "resume"], nargs="?", default="all")
    selected = parser.parse_args().workflow
    ordered = [*CHECKS, "migration", "resume"]
    for workflow in ordered if selected == "all" else [selected]:
        with TemporaryDirectory(prefix="axial-workflow-") as folder:
            path = Path(folder) / "fixture.sqlite3"
            if workflow == "resume":
                resume(path, endpoint)
            else:
                handler = migration if workflow == "migration" else CHECKS[workflow]
                with endpoint(path) as call:
                    handler(call)


if __name__ == "__main__":
    main()
