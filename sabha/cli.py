"""sabha serve | run "goal" | worker"""
from __future__ import annotations

import argparse
import os
import textwrap

from .core import Sabha


def main(argv=None):
    p = argparse.ArgumentParser(prog="sabha", description="agents that plan, use tools, remember, and ask a person when unsure")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="API + web page + a worker, on one port"); s.add_argument("--port", type=int, default=8090)
    s.add_argument("--no-worker", action="store_true", help="run workers separately with `sabha worker`")
    r = sub.add_parser("run", help="run one goal here, answering questions in the terminal"); r.add_argument("goal")
    sub.add_parser("worker", help="a worker that takes runs from the queue")
    a = p.parse_args(argv)
    if a.cmd == "serve":
        import uvicorn
        from .api import create_app
        uvicorn.run(create_app(worker=not a.no_worker), host="0.0.0.0", port=a.port)
    elif a.cmd == "worker":
        print("worker started; Ctrl+C to stop")
        Sabha().work()
    else:
        sb = Sabha()
        rid = sb.start(a.goal)
        while True:
            sb.drain()
            v = sb.view(rid)
            if v["status"] == "waiting":
                pend = v["pending"][0]
                pl = pend["payload"]
                print(f"\n❓ {pl.get('question')}")
                if pend["kind"] == "approval":
                    print(textwrap.indent(f"{pl['tool']}: {pl['args']}", "   "))
                    yes = input("   approve? [y/N] ").strip().lower() == "y"
                    sb.respond(rid, pend["id"], "approve" if yes else "reject")
                else:
                    if pl.get("draft"):
                        print(textwrap.indent(pl["draft"], "   "))
                    sb.respond(rid, pend["id"], "answer", input("   your answer: "))
                continue
            print("\n".join(f"[{st['agent'] or '-':10}] {' / '.join(st['summary'].split(chr(10)))[:110]}" for st in v["steps"]))
            print("\n" + (v["state"].get("final") or v["state"].get("error") or v["status"]))
            break


if __name__ == "__main__":
    main()
