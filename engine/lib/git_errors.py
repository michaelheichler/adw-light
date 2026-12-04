from __future__ import annotations

import sys


class GitPortError(Exception):
    pass


class NotARepository(GitPortError):
    pass


for _module_name in ("lib.git_errors", "engine.lib.git_errors", "git_errors"):
    sys.modules.setdefault(_module_name, sys.modules[__name__])
