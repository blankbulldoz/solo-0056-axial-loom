from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory

from .connection import endpoint
from .recheck import CHECKS as RECHECK
from .workflows import CHECKS, resume


def main():
    parser = ArgumentParser(description="通过 HTTP 核验轴谱的生产工作流")
    choices = ["all", *CHECKS, *RECHECK, "resume"]
    parser.add_argument("workflow", choices=choices, nargs="?", default="all")
    selected = parser.parse_args().workflow
    queue = [*CHECKS, *RECHECK, "resume"] if selected == "all" else [selected]
    for workflow in queue:
        with TemporaryDirectory(prefix="axial-workflow-") as folder:
            path = Path(folder) / "fixture.sqlite3"
            if workflow == "resume":
                resume(path, endpoint)
            else:
                check = RECHECK.get(workflow, CHECKS.get(workflow))
                with endpoint(path) as call:
                    check(call)


if __name__ == "__main__":
    main()
