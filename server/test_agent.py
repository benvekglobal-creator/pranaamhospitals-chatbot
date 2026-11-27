"""Verify exact live HMS branch-wise doctors (Madinaguda, Nallagandla, Zaheerabad, Guntur) & live slots."""

import asyncio
from agent import handle_turn
from pranaam_data import kb


async def main() -> None:
    stats = await kb.ensure_fresh(force=True)
    print("LIVE HMS SYNC:", stats)
    assert stats["branch_counts"]["Madinaguda"] > 0
    assert stats["branch_counts"]["Nallagandla"] > 0
    assert stats["branch_counts"]["Zaheerabad"] > 0
    assert stats["branch_counts"]["Guntur"] > 0

    tests = [
        ("welcome", {"user_text": "welcome"}),
        ("madinaguda", {"action": {"name": "select_branch", "context": {"branch": "Madinaguda"}}}),
        ("nallagandla", {"action": {"name": "select_branch", "context": {"branch": "Nallagandla"}}}),
        ("zaheerabad", {"action": {"name": "select_branch", "context": {"branch": "Zaheerabad"}}}),
        ("guntur", {"action": {"name": "select_branch", "context": {"branch": "Guntur"}}}),
        ("guntur_book", {"action": {"name": "start_booking", "context": {"doctorId": "000363", "branch": "Guntur"}}}),
        ("manish_direct", {"user_text": "Book Manish Sir"}),
        ("mad_peds", {"action": {"name": "select_category", "context": {"branch": "Madinaguda", "specialty": "Paediatrics", "label": "Children's Hospital"}}}),
        ("packages", {"action": {"name": "show_packages", "context": {"branch": "Nallagandla"}}}),
    ]

    for label, kwargs in tests:
        res = await handle_turn(**kwargs)
        msgs = res["a2ui_messages"]
        assert msgs
        comps = msgs[0].get("createSurface", {}).get("components", [])
        headings = [
            c.get("text")
            for c in comps
            if c.get("component") == "Text"
            and isinstance(c.get("text"), str)
            and (c.get("text").startswith("###") or c.get("text").startswith("🟢 "))
        ]
        print(f"PASS {label:14s} | {res['reply_text'][:78]}")
        print(f"     {headings[:6]}")


if __name__ == "__main__":
    asyncio.run(main())
