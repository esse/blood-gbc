"""Private, isolated QuickJS subprocess. The wire format is one JSON value per line."""

import json
import sys
from pathlib import Path


def main():
    import quickjs

    if sys.platform.startswith("linux"):
        import resource

        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        cap = 512 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (cap, cap))

    script = Path(__file__).with_name("js_runtime.js").read_text(encoding="utf-8")
    modules = {}
    folders = {}
    for line in sys.stdin.buffer:
        try:
            request = json.loads(line)
            key = request["id"]
            action = request["action"]
            if action == "files":
                folders[key] = request["files"]
                result = True
            else:
                if action == "load":
                    ctx = quickjs.Context()
                    ctx.set_memory_limit(24 * 1024 * 1024)
                    ctx.set_max_stack_size(512 * 1024)
                    ctx.set_time_limit(0.35)
                    run = ctx.eval(script)
                    request["files"] = folders[request["folder"]]
                else:
                    if key not in modules:
                        raise ValueError("unavailable JavaScript event module")
                    ctx, run = modules[key]
                run(json.dumps(request, ensure_ascii=False))
                for _ in range(1024):
                    if not ctx.execute_pending_job():
                        break
                else:
                    raise ValueError("JavaScript job limit exceeded")
                value = run("")
                if not isinstance(value, str) or len(value) > 1024 * 1024:
                    raise ValueError("invalid or oversized JavaScript result")
                result = json.loads(value)
                if action == "load":
                    modules[key] = (ctx, run)
            reply = {"result": result}
        except (
            quickjs.JSException,
            ValueError,
            MemoryError,
            TypeError,
            RecursionError,
            KeyError,
        ) as exc:
            detail = str(exc).splitlines()
            reply = {"error": detail[0][:400] if detail else "JavaScript failed"}
        print(json.dumps(reply, allow_nan=False, separators=(",", ":")), flush=True)


if __name__ == "__main__":
    main()
