"""Template-only ranking explanation. Linear weights => per-dimension deltas explain 'A above B' without an LLM."""
from __future__ import annotations

NAMES = {"suitability": "Recording suitability", "feasibility": "Deployment feasibility",
         "contact": "Contact accessibility", "confidence": "Business confidence"}

def top_component_diff(ca: list, cb: list):
    da = {c["label"]: c for c in ca}; best = None
    for c in cb:
        a = da.get(c["label"])
        if a and (best is None or abs(a["points"] - c["points"]) > abs(best[0]["points"] - best[1]["points"])):
            best = (a, c)
    return best

def why_above(a: dict, b: dict, weights: dict) -> dict:
    """a,b: {name, scores{dim:{score,components}}, total}. Returns structured + rendered explanation."""
    wsum = sum(weights.values())
    deltas = []
    for k, w in weights.items():
        d = (a["scores"][k]["score"] - b["scores"][k]["score"]) * w / wsum
        deltas.append(dict(dimension=k, delta=round(d, 2), a=a["scores"][k]["score"], b=b["scores"][k]["score"]))
    deltas.sort(key=lambda x: -abs(x["delta"]))
    lines = []
    for d in deltas[:3]:
        if abs(d["delta"]) < 0.05: continue
        diff = top_component_diff(a["scores"][d["dimension"]]["components"], b["scores"][d["dimension"]]["components"])
        extra = f" ({diff[0]['label']}: {diff[0]['note'] or diff[0]['basis']} vs {diff[1]['note'] or diff[1]['basis']})" if diff and diff[0]["points"] != diff[1]["points"] else ""
        lines.append(f"{NAMES[d['dimension']]} {d['delta']:+.1f} weighted pts ({d['a']} vs {d['b']}){extra}")
    return dict(a=a["name"], b=b["name"], total_a=a["total"], total_b=b["total"], deltas=deltas,
                text=f"{a['name']} ({a['total']}) vs {b['name']} ({b['total']}): " + ("; ".join(lines) or "scores are effectively tied"))
