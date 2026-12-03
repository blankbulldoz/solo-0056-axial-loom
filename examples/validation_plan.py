"""运行多折前向验证计划的完整演示（真实 HTTP 出入口 + 临时或指定数据库）。

用法：

    python3 -m examples.validation_plan                 # 临时数据库，结束即清理
    python3 -m examples.validation_plan --db demo.sqlite3  # 保留数据库供服务端重启打开

演示覆盖：重复提交同一计划的身份、迟到修订后重开已冻结计划的边界、
各折结果比较，以及新增一个重叠折的重跑成本估算。
"""

from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory

from .connection import endpoint
from .validation_flow import run_validation_story


def main():
    parser = ArgumentParser(description="轴谱多折前向验证计划演示")
    parser.add_argument("--db", help="SQLite 路径；不给定则使用临时目录")
    args = parser.parse_args()
    if args.db:
        with endpoint(args.db) as call:
            run_validation_story(call)
    else:
        with TemporaryDirectory(prefix="axial-validation-") as folder:
            database = Path(folder) / "validation.sqlite3"
            with endpoint(database) as call:
                run_validation_story(call)
    print("\n提示：也可启动 `python3 -m axial --port 8756`，在「前向验证」阶段")
    print("点击「导入验证演示」后逐折建立计划、比较结果与估算重叠折成本。")


if __name__ == "__main__":
    main()
