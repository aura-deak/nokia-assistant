#!/usr/bin/env python3
"""从当前 venv 的包元数据生成 LICENSES 清单（项目名 → 许可证）。
用法：.venv/bin/python tools/gen_licenses.py
每次升级依赖后跑一次，把变更连同依赖更新一起提交。
许可证判断优先级：License-Expression → License 字段 → 分类器；
取不到时回退 UNKNOWN（对应包的 LICENSE 文件通常还在 wheel 里）。"""

import os
import re
import sys
from importlib import metadata

# 分类器许可证名 → SPDX 短名（本项目依赖里出现过的）
_KNOWN = {
    "MIT License": "MIT",
    "MIT-CMU": "MIT-CMU",
    "BSD License": "BSD",
    "Apache Software License": "Apache-2.0",
    "Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
    "BSD-2-Clause": "BSD-2-Clause",
    "Apache-2.0 AND CNRI-Python": "Apache-2.0 AND CNRI-Python",
}

HEAD = """\
# 第三方依赖许可证清单
#
# 由 tools/gen_licenses.py 从 venv 包元数据自动生成，请勿手改。
# 依赖变更后重新运行：.venv/bin/python tools/gen_licenses.py
"""


def _license_of(dist):
    md = dist.metadata
    expr = (md.get_all("License-Expression") or [""])[0]
    if expr:
        return expr.strip()
    lic = " / ".join((c if isinstance(c, str) else c.value)
                     for c in (md.get_all("License") or []) if c)
    if lic:
        first = lic.split("\n")[0].strip()
        if len(first) < 80 and "copyright" not in first.lower():
            return _KNOWN.get(first, first)
    cls = md.get_all("Classifier") or []
    names = [c.split("::")[-1].strip() for c in cls if "License ::" in c]
    if names:
        return " / ".join(_KNOWN.get(n, n) for n in names)
    return "UNKNOWN"


def main():
    rows = []
    for d in metadata.distributions():
        name = d.metadata["Name"]
        if not name:
            continue
        rows.append((name, _license_of(d)))
    rows.sort(key=lambda r: r[0].lower())
    out = [HEAD, ""]
    for name, lic in rows:
        out.append("%s: %s" % (name, lic))
    text = "\n".join(out).rstrip() + "\n"
    path = os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "LICENSES")
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    unknown = sum(1 for _, l in rows if l == "UNKNOWN")
    print("wrote %s: %d packages, %d unknown" % (path, len(rows), unknown))
    for n, l in rows:
        if l == "UNKNOWN":
            print("  UNKNOWN:", n, file=sys.stderr)


if __name__ == "__main__":
    main()
