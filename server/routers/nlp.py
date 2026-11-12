"""Natural language print command parsing routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from .common import NlpParseRequest

router = APIRouter()


@router.post("/smart/nlp-parse")
async def parse_nlp_print_command_route(body: NlpParseRequest) -> dict[str, Any]:
    """Parse a natural language Turkish print instruction into structured print settings."""
    from core.nlp_parser import parse_print_command_async

    clean_prompt = (body.prompt or "").strip()
    if not clean_prompt:
        raise HTTPException(
            status_code=400,
            detail="Lütfen bir yazdırma tercihi yazın.",
        )
    if len(clean_prompt) > 500:
        raise HTTPException(
            status_code=400,
            detail="Komut metni çok uzun (maksimum 500 karakter) / Prompt exceeds 500 characters.",
        )

    parsed = await parse_print_command_async(
        clean_prompt,
        files=[f.model_dump() for f in body.files] if body.files else None,
        active_index=body.active_index,
    )
    return {
        "action": parsed.get("action", "set_settings"),
        "target": parsed.get("target"),
        "duration_minutes": parsed.get("duration_minutes"),
        "copies": parsed["copies"],
        "color": parsed["color"],
        "duplex": parsed["duplex"],
        "page_range": parsed["page_range"],
        "orientation": parsed["orientation"],
        "paper_size": parsed.get("paper_size", "A4"),
        "nup": parsed.get("nup", 1),
        "rotation": parsed.get("rotation", 0),
        "image_filter": parsed.get("image_filter", "original"),
        "ambiguous": bool(parsed.get("ambiguous", False)),
        "clarification": parsed.get("clarification"),
        "operations": parsed.get("operations", []),
        "source": parsed.get("source", "fallback"),
    }
