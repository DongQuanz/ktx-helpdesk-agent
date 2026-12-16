"""Giao diện dòng lệnh.

python -m helpdesk.cli chat                        trò chuyện như sinh viên
python -m helpdesk.cli ask "Đơn KT1024 tới đâu?"   hỏi một câu
python -m helpdesk.cli pending                     nhân viên xem yêu cầu chờ duyệt
python -m helpdesk.cli approve <thread_id> --staff lan [--amount 200000]
python -m helpdesk.cli reject <thread_id> --staff lan --note "Đã qua hạn"
"""
import argparse

from helpdesk import returns
from helpdesk.app import STATE_DIR, handle, new_context
from helpdesk.contracts import Decision


def show(reply) -> None:
    extra = "".join(f" · {name} {value}" for name, value in
                    (("ticket", reply.ticket_id), ("chờ duyệt", reply.thread_id)) if value)
    print(f"Agent: {reply.text}\n  [{reply.status}{extra}]")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("chat")
    commands.add_parser("ask").add_argument("message")
    commands.add_parser("pending")
    for name in ("approve", "reject"):
        command = commands.add_parser(name)
        command.add_argument("thread_id")
        command.add_argument("--staff", required=True)
        command.add_argument("--note", default="")
        if name == "approve":
            command.add_argument("--amount", type=int)
    args = parser.parse_args()

    ctx = new_context()
    if args.command == "ask":
        show(handle(args.message, ctx))
    elif args.command == "pending":
        waiting = returns.pending(STATE_DIR)
        if not waiting:
            print("Không có yêu cầu nào chờ duyệt.")
        for item in waiting:
            print(f"{item.thread_id}  {item.order_id} · {item.item}\n"
                  f"  {item.action} {item.amount_vnd:,}đ · {item.reason_code}\n"
                  f"  Căn cứ: {item.explanation}\n  Sinh viên nói: {item.summary}")
    elif args.command in ("approve", "reject"):
        decision = Decision(action=args.command, staff=args.staff, note=args.note, amount_vnd=getattr(args, "amount", None))
        show(returns.resume(args.thread_id, decision, ctx))
    else:
        print(f"Phiên {ctx.session_id}. Gõ 'thoát' để kết thúc.")
        while True:
            try:
                message = input("Bạn: ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if message.lower() in ("thoát", "thoat", "exit", "quit"):
                break
            if message:
                show(handle(message, ctx))


if __name__ == "__main__":
    main()
