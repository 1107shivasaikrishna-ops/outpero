"""Phase 3 interactive terminal tester for the AI Caller agent (EN / TE / HI)."""
from __future__ import annotations

import argparse
import asyncio

from app.agent.core import agent_engine
from app.db.session import AsyncSessionLocal


async def run_cli(phone: str, language: str | None) -> None:
    async with AsyncSessionLocal() as db:
        session, greeting, lead = await agent_engine.start_session(
            db, phone=phone, language=language, provider="chat"
        )
        print(f"\n[Session {session.session_id[:8]} | Lead stage: {lead.stage.value}]")
        print(f"Agent: {greeting}\n")
        try:
            while True:
                user_text = input("You: ").strip()
                if not user_text or user_text.lower() in ("quit", "exit"):
                    break
                res = await agent_engine.handle_message(db, session.session_id, user_text)
                print(
                    f"Agent ({res.language} | {res.state} | {res.latency_ms}ms | "
                    f"stuck={res.stuck_count} | stage={res.lead_stage.value}): {res.reply}\n"
                )
                if res.handover_triggered:
                    print("[Call transferred to human team]")
                    break
                if res.appointment:
                    print(
                        f"[Booking saved: id={res.appointment.id} status={res.appointment.status.value} "
                        f"email={res.appointment.email_status.value}]\n"
                    )
        finally:
            call = await agent_engine.end_session(db, session.session_id)
            if call:
                print(f"[Call ended: status={call.status.value}, est_cost=₹{call.estimated_cost_inr}]")


def main() -> None:
    parser = argparse.ArgumentParser(description="Interactive text chat for AI Caller App")
    parser.add_argument("--phone", default="+919876500001")
    parser.add_argument("--lang", choices=["en-IN", "te-IN", "hi-IN"], default=None)
    args = parser.parse_args()
    asyncio.run(run_cli(args.phone, args.lang))


if __name__ == "__main__":
    main()
