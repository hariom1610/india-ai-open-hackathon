---
trigger: always_on
---
For every UI change, read and follow the unslop skill in
.agents/skills/unslop before editing.
These project choices override the skill:
- One light, natural theme. No theme switcher.
- Background #F7F5EF, surface #FFFFFF, text #1F2A22, muted #5C665E,
  border #DDD8CC, primary #2F6B45, wicket #B23A2E, four #2B5C8A,
  six #7A5A12.
- No gradients, glows, glass blur, floating orbs, 3D tilt or shimmer.
- No paid image generation.
Motion (use Motion-Primitives components already in the project):
- Text Effect for titles, headings and empty states, once per visit.
- Sliding Number for score, run rate and points.
- Animated Background for tabs; Transition Panel between tabs.
- Animate only new balls, never balls replayed after a reconnect.
- 150-300 ms. No endless loops except the live indicator.
- Respect reduced motion. Screen readers get the final text and score.
- Animation must never delay a score update or block a tap.
