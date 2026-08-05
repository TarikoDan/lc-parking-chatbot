"""
Manual debug script for the HITL agent.

Flags:
  --check   <reservation_id>                    Review a reservation
  --approve <reservation_id> <space_code>        Approve with space
  --reject  <reservation_id>                     Reject a reservation
  --list                                         List all pending reservations

Usage examples:
    python scripts/run_hitl.py --list
    python scripts/run_hitl.py --check <reservation_uuid>
    python scripts/run_hitl.py --ask "Show pending reservations for today"
    python scripts/run_hitl.py --approve <reservation_uuid> 0-A-03-s
    python scripts/run_hitl.py --reject <reservation_uuid> --comment "Parking opens later on this date."
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from dotenv import load_dotenv

load_dotenv()

from agents.hitl_agent import (
    BatchActionProposal,
    build_hitl_model,
    run_admin_assistant,
)
from agents.tools.hitl_tools import (
    approve_reservation,
    get_pending_reservations,
    reject_reservation,
)
from config.settings import SpaceType
from utils.time_utils import parking_now_text


def print_header() -> None:
    print()
    print("╔══════════════════════════════════════════════════════╗")
    print("║      🔐 LC Parking — HITL Admin Debug Tool            ║")
    print("╚══════════════════════════════════════════════════════╝")
    print(f"  Current LC Parking time: {parking_now_text()}")
    print()


def print_section(title: str) -> None:
    print(f"\n{'═' * 64}")
    print(f"  {title}")
    print(f"{'═' * 64}")


def print_proposal(proposal: BatchActionProposal) -> None:
    """Display a proposal without applying it."""
    print("\n⚠️  PROPOSAL STAGED — NOTHING HAS BEEN APPLIED")
    print(f"  Action:                 {proposal.display_action}")
    print(f"  Affected reservations:  {len(proposal.reservation_ids)}")

    references = [reservation_id[:8].upper() for reservation_id in proposal.reservation_ids]
    print(f"  References:             {', '.join(references)}")

    if proposal.action == "bulk_approve":
        print(
            "  Preferred zones:        "
            f"{', '.join(proposal.preferred_zones) or 'No preference'}"
        )
        print(
            "  Excluded levels:        "
            f"{', '.join(proposal.excluded_levels) or 'None'}"
        )

    if proposal.admin_comment:
        print(f"  Customer comment:       {proposal.admin_comment}")


def do_list(date: str, space_type: str) -> None:
    """List pending reservations without calling the LLM."""
    print_section("Pending Reservations")

    result = get_pending_reservations.invoke(
        {
            "date": date,
            "space_type": space_type,
        }
    )
    print(result)


def do_check(reservation_id: str) -> None:
    """Ask the HITL agent to inspect one reservation."""
    print_section(f"HITL Review — {reservation_id[:8].upper()}")

    model = build_hitl_model()

    instruction = (
        f"Review reservation {reservation_id}. "
        "Show its details, current status, and compatible available spaces. "
        "Do not stage an approval or rejection proposal."
    )

    result, _ = run_admin_assistant(
        instruction=instruction,
        current_datetime=parking_now_text(),
        hitl_model=model,
    )

    print(result.content)

    if result.proposal:
        print("\n⚠️ Unexpected proposal was created during a read-only check:")
        print_proposal(result.proposal)


def do_ask(instruction: str) -> None:
    """
    Send a natural-language admin instruction to the HITL planning agent.

    The agent may return:
    - a read-only answer, or
    - a staged proposal requiring later confirmation.
    """
    print_section("HITL Admin Assistant")

    model = build_hitl_model()

    print(f"Admin instruction:\n  {instruction}\n")
    print("⏳ HITL agent is analysing...\n")

    result, _ = run_admin_assistant(
        instruction=instruction,
        current_datetime=parking_now_text(),
        hitl_model=model,
    )

    print(result.content)

    if result.proposal:
        print_proposal(result.proposal)


def do_approve(
        reservation_id: str,
        space_code: str,
        comment: str,
) -> None:
    """
    Explicit manual single approval.

    This bypasses proposal staging intentionally because entering the complete
    CLI command including reservation and space is the admin's explicit action.
    The underlying tool still validates status, type, and time conflict.
    """
    print_section(
        f"Manual Approval — {reservation_id[:8].upper()} → {space_code}"
    )

    result = approve_reservation.invoke(
        {
            "reservation_id": reservation_id,
            "space_code": space_code,
            "admin_comment": comment,
        }
    )
    print(result)


def do_reject(reservation_id: str, comment: str) -> None:
    """Explicit manual single rejection."""
    print_section(f"Manual Rejection — {reservation_id[:8].upper()}")

    if not comment.strip():
        print("❌ Rejection requires --comment with a customer-facing reason.")
        return

    result = reject_reservation.invoke(
        {
            "reservation_id": reservation_id,
            "admin_comment": comment,
        }
    )
    print(result)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="LC Parking — HITL Agent Debug Tool",
        formatter_class=argparse.RawTextHelpFormatter,
    )

    actions = parser.add_mutually_exclusive_group(required=True)

    actions.add_argument(
        "--list",
        action="store_true",
        help="List pending reservations without an LLM call.",
    )
    actions.add_argument(
        "--check",
        metavar="RESERVATION_ID",
        help="Ask HITL agent to inspect one reservation.",
    )
    actions.add_argument(
        "--ask",
        metavar="INSTRUCTION",
        help="Send a natural-language instruction to the HITL agent.",
    )
    actions.add_argument(
        "--approve",
        nargs=2,
        metavar=("RESERVATION_ID", "SPACE_CODE"),
        help="Explicitly approve one reservation and assign a space.",
    )
    actions.add_argument(
        "--reject",
        metavar="RESERVATION_ID",
        help="Explicitly reject one reservation.",
    )

    parser.add_argument(
        "--date",
        default="",
        metavar="YYYY-MM-DD",
        help="Optional date filter for --list.",
    )
    parser.add_argument(
        "--type",
        dest="space_type",
        choices=SpaceType.ALL,
        default="",
        help="Optional space-type filter for --list.",
    )
    parser.add_argument(
        "--comment",
        default="",
        metavar="TEXT",
        help="Customer-facing comment for approve/reject actions.",
    )
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    print_header()

    if args.list:
        do_list(args.date, args.space_type)

    elif args.check:
        do_check(args.check)

    elif args.ask:
        do_ask(args.ask)

    elif args.approve:
        reservation_id, space_code = args.approve
        do_approve(reservation_id, space_code, args.comment)

    elif args.reject:
        do_reject(args.reject, args.comment)

    print()


if __name__ == "__main__":
    main()
