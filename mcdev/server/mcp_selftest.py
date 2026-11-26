"""
Ручная проверка MCP-сервера mcdev без Claude Code: поднимает сервер по stdio и зовёт инструменты.

  python mcp_selftest.py list
  python mcp_selftest.py call mc_projects
  python mcp_selftest.py call mc_launch '{"project":"mymod","world":"McTest"}'
  python mcp_selftest.py batch steps.json      # [["mc_launch", {...}], ["mc_screenshot", {}], ...]

Картинки из ответов сохраняются в ./selftest-out/*.png.
"""
import base64
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(os.getcwd(), "selftest-out")


class Client:
    def __init__(self):
        self.p = subprocess.Popen([sys.executable, os.path.join(HERE, "mcdev_mcp.py")],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.n = 0
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "selftest", "version": "0"}})

    def rpc(self, method, params):
        self.n += 1
        self.p.stdin.write((json.dumps({"jsonrpc": "2.0", "id": self.n, "method": method,
                                        "params": params}) + "\n").encode("utf-8"))
        self.p.stdin.flush()
        return json.loads(self.p.stdout.readline().decode("utf-8"))

    def call(self, name, args):
        r = self.rpc("tools/call", {"name": name, "arguments": args})
        res = r.get("result", r)
        for i, c in enumerate(res.get("content", [])):
            if c["type"] == "image":
                os.makedirs(OUT, exist_ok=True)
                path = os.path.join(OUT, f"{name}_{self.n}_{i}.png")
                open(path, "wb").write(base64.b64decode(c["data"]))
                print(f"[image -> {path}]")
            else:
                print(c.get("text"))
        if res.get("isError"):
            print("!! isError")
        return res


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    c = Client()
    cmd = sys.argv[1]
    if cmd == "list":
        for t in c.rpc("tools/list", {})["result"]["tools"]:
            print(t["name"], "-", t["description"][:90])
    elif cmd == "call":
        args = json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}
        c.call(sys.argv[2], args)
    elif cmd == "batch":
        for name, args in json.load(open(sys.argv[2], encoding="utf-8")):
            print(f"===== {name} {json.dumps(args, ensure_ascii=False)}")
            c.call(name, args)


if __name__ == "__main__":
    main()
