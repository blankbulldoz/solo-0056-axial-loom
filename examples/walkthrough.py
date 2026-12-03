from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory

from .connection import endpoint
from .lineage import CHECKS as LINEAGE_CHECKS, RESUME as LINEAGE_RESUME
from .workflows import CHECKS, resume


def main():
    parser = ArgumentParser(description="通过 HTTP 核验轴谱的生产工作流")
    choices = ["all", *CHECKS, "resume", *LINEAGE_CHECKS, *LINEAGE_RESUME]
    parser.add_argument("workflow", choices=choices, nargs="?", default="all")
    selected = parser.parse_args().workflow
    in_session = {**CHECKS, **LINEAGE_CHECKS}
    cross_process = {"resume": resume, **LINEAGE_RESUME}
    if selected == "all":
        queue = [("session", name, check) for name, check in in_session.items()]
        queue += [("process", name, operation) for name, operation in cross_process.items()]
    elif selected in cross_process:
        queue = [("process", selected, cross_process[selected])]
    else:
        queue = [("session", selected, in_session[selected])]
    for kind, name, operation in queue:
        with TemporaryDirectory(prefix="axial-workflow-") as folder:
            path = Path(folder) / "fixture.sqlite3"
            if kind == "process":
                operation(path, endpoint)
            else:
                with endpoint(path) as call:
                    operation(call)


if __name__ == "__main__":
    main()
