"""Render docs/architecture.png. Run from the repo root:

    python docs/make_architecture.py

Kept in the repo so the diagram is reproducible rather than a binary nobody can edit.
"""
from __future__ import annotations

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch, FancyArrowPatch

INK = "#1f2933"
MUTED = "#5b6b7b"
BLUE_F, BLUE_E = "#e8f0fb", "#2f6fb5"
GREEN_F, GREEN_E = "#e8f5ec", "#2f7d4f"
AMBER_F, AMBER_E = "#fdf3e3", "#a9700f"
GREY_F, GREY_E = "#f2f4f6", "#8a97a5"
RED_E = "#b3402f"
PURPLE_E = "#6d4aa8"

fig, ax = plt.subplots(figsize=(8.6, 5.2), dpi=200)
ax.set_xlim(0, 100)
ax.set_ylim(0, 60)
ax.axis("off")


def box(x, y, w, h, title, sub=None, face=GREY_F, edge=GREY_E, title_size=8.6,
        sub_size=7.2, dashed=False, title_dy=0.62, sub_dy=0.3):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.25,rounding_size=0.8",
                                linewidth=1.1, edgecolor=edge, facecolor=face,
                                linestyle="--" if dashed else "-", zorder=2))
    if sub:
        ax.text(x + w / 2, y + h * title_dy, title, ha="center", va="center",
                fontsize=title_size, color=INK, fontweight="bold", zorder=3)
        ax.text(x + w / 2, y + h * sub_dy, sub, ha="center", va="center", fontsize=sub_size,
                color=MUTED, zorder=3, linespacing=1.4)
    else:
        ax.text(x + w / 2, y + h * title_dy, title, ha="center", va="center",
                fontsize=title_size, color=INK, fontweight="bold", zorder=3)


def arrow(p1, p2, label=None, color=BLUE_E, dashed=False, angle=None, size=6.9,
          label_xy=None, style="-|>"):
    kw = dict(arrowstyle=style, mutation_scale=11, linewidth=1.2, color=color, zorder=4,
              linestyle="--" if dashed else "-", shrinkA=1, shrinkB=1)
    if angle:
        kw["connectionstyle"] = f"angle,angleA={angle[0]},angleB={angle[1]},rad=4"
    ax.add_patch(FancyArrowPatch(p1, p2, **kw))
    if label and label_xy:
        ax.text(label_xy[0], label_xy[1], label, ha="center", va="center", fontsize=size,
                color=MUTED, style="italic", zorder=5,
                bbox=dict(boxstyle="round,pad=0.18", facecolor="white", edgecolor="none"))


# ---------------------------------------------------------------- alert queue
box(1.5, 41, 13, 9.5, "Alert queue", "6 rules\n131 alerts")

# ------------------------------------------------------- ADK pipeline block
ax.add_patch(FancyBboxPatch((17.5, 24.5), 38, 30,
                            boxstyle="round,pad=0.3,rounding_size=1.0",
                            linewidth=1.3, edgecolor="#3d4d5c", facecolor="#fafbfc",
                            linestyle=(0, (5, 3)), zorder=1))
ax.text(19.2, 52.6, "ADK SequentialAgent", fontsize=8.4, color=INK, fontweight="bold", zorder=3)

box(20.5, 42, 32, 8.6, "investigator", "LlmAgent · 7 read-only tools", face=BLUE_F, edge=BLUE_E)
box(20.5, 27, 32, 8.6, "adjudicator", "LlmAgent · no tools, decides from the case file",
    face=GREEN_F, edge=GREEN_E)
arrow((14.7, 45.7), (17.3, 45.7), color=GREY_E)
arrow((36.5, 41.8), (36.5, 35.8), color=GREEN_E, label="case file (output_key)",
      label_xy=(36.5, 38.8))

# ------------------------------------------------------------------ tools
box(59.5, 42, 17.5, 8.6, "tool layer", "budget 8\naccount ids masked")
box(80, 42, 18.5, 8.6, "SQLite", "KYC · transactions\nwatchlist · prior cases")
arrow((52.8, 46.3), (59.2, 46.3), label="tool call", label_xy=(56, 47.9))
arrow((77.2, 46.3), (79.8, 46.3), color=GREY_E)

# -------------------------------------------------------------- guardrails
box(59.5, 23, 17.5, 15, "guardrail callbacks", None, face=AMBER_F, edge=AMBER_E,
    title_size=8.3, title_dy=0.93)
for i, c in enumerate(["schema: closed set", "evidence: ids must exist",
                       "numbers: from a tool only", "sanctions: forces SAR",
                       "failure: fail closed"]):
    ax.text(60.7, 33.4 - i * 2.35, "· " + c, fontsize=7.3, color=INK, va="center", zorder=3)
arrow((52.8, 31.3), (59.2, 31.3), color=GREEN_E, label="answer", label_xy=(56, 32.9))

# ----------------------------------------------------------------- outcome
box(80, 30.5, 18.5, 9, "decision + narrative", "escalate or close\nwith cited evidence",
    face=GREEN_F, edge=GREEN_E)
box(80, 19.5, 18.5, 7.4, "human reviewer", "signs off, files the report", sub_size=6.7)
arrow((77.2, 35), (79.8, 35), color=GREEN_E)
arrow((89.2, 30.3), (89.2, 27.1), color=GREY_E)

# --------------------------------------------------------------- audit log
box(57, 9.5, 41.5, 7.2, "hash-chained audit log",
    "one record per tool call, model turn, guardrail result\nand decision · tamper-evident",
    face="#eef1f5", edge="#3d4d5c", title_size=8.3, sub_size=6.9)
arrow((77.6, 41.8), (78.6, 16.9), color=RED_E, dashed=True, angle=(0, 90))
arrow((68.2, 22.8), (68.2, 16.9), color=RED_E, dashed=True)

# -------------------------------------------------------------- model slot
box(17.5, 1.2, 36, 9.2, "model slot (swappable)", None, face="#f6f0fb", edge=PURPLE_E,
    title_size=8.3, title_dy=0.87)
for x, w, label in ((19.3, 15.6, "Gemini 2.5 Flash"), (36.4, 15.6, "local BaseLlm (offline)")):
    ax.add_patch(FancyBboxPatch((x, 2.3), w, 3.3, boxstyle="round,pad=0.2,rounding_size=0.5",
                                linewidth=1.0, edgecolor=PURPLE_E, facecolor="white", zorder=3))
    ax.text(x + w / 2, 3.95, label, ha="center", va="center", fontsize=7.6, color=INK, zorder=4)
arrow((36.5, 10.6), (36.5, 24.2), color=PURPLE_E, dashed=True, style="<|-|>",
      label="swap the model, nothing else changes", label_xy=(42.5, 17.5))

plt.tight_layout(pad=0.1)
plt.savefig("docs/architecture.png", dpi=200, facecolor="white", bbox_inches="tight",
            pad_inches=0.12)
print("written docs/architecture.png")
