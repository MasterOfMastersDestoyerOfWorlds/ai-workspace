---
name: reference-curves
description: Model a film part in Ixdar's DSL to match a reference by building along the reference's own curves, never straight pipes and bare primitives. Trellis (Comfy Desktop) gives a reference mesh only; `ixdar-cli surface-ridges` extracts its major ridge and valley lines as 3D curves; the part is swept, bent and cut along those curves, then detailed from a second, fine ridge pass. Checks and an independent judge come before anything reaches the user. Use for every organic or carved film part (furniture, trees, armour, figures) and when briefing an agent on one.
---

# Building a part along its reference curves

The user, 2026-12-12: "have to have curves, cannot jsut use straight piupes", and "I think the
first step should be to use the existing principal curve detector ... to get the major curves adn
export them to the agent then have them use thsoe to maketh finer detail work". Earlier parts
failed because agents eyeballed a picture and placed cylinders and boxes. This method takes the
shape's curves from a measured reference instead.

Read `dsl-modelling` (grammar, nodes, step 7: only finished work goes to the user) and
`create-node` (before any new node) alongside this skill.

## 1. Reference mesh (Trellis, reference only)

- Find or make a reference picture of the subject: a museum photo, the user's own reference
  (on the ticket), or a concept made with Comfy. Record its source in the part's `SOURCES.md`.
- Make a Trellis mesh of it through **Comfy Desktop only**, with `tools/comfy_run.py` in
  cromwell_movie. Never start a bare ComfyUI; the `comfy_guard` hook refuses it.
- Scale it to the subject's real size (metres) and orient it: +Y up, the front facing +Z.
- The Trellis mesh is **never** the part. Nothing from it ships; the user, 2026-12-12: "just use
  the trellis as the reference and then I dont think anything needs to actually be trellis in the
  end".
- A part with a pose or state rule from the ticket (the willow: no wind, the base tree before any
  animation) follows the rule in the reference too.

## 2. Major curves

- Run `ixdar-cli surface-ridges --mesh <reference> --coarser <n>` (levels left out below the full
  fit; 2 or 3 for a Trellis mesh) and a higher `--strength` so only the big ridges and
  valleys come out, with its 3D curve export (`.dsl` of curve statements in world space). Until
  that export is on master, the ticket that adds it is the blocker: say so, don't trace by eye.
- Add each principal view's silhouette and the sharp feature edges.
- Save the raw curves under the worktree's `tmp/` with a capture of them over the reference.

## 3. Clean curves

- Fit each line to a few control points, mirror where the subject is symmetric, and drop
  fragments shorter than the detail you will build.
- Name each curve after what it is: `arm_scroll_l`, `crest_outline`, `trunk_spine`.
- Capture the named curves over the reference from the front, side and top, and check every major
  form has a curve before building anything.

## 4. Build along the curves

- Every part follows one of the curves: swept along it (`curve_to_mesh` with a profile), bent onto
  it (`deform_along_curve`), or cut from its outline.
- A straight segment or a bare primitive is allowed only where the reference is straight; list
  each one, with the reason, in the ticket's review summary.
- Reusable shapes (edge rolls, scrolls, turned posts, branches, lames) go into a DSL library under
  `ixdar-app/src/main/resources/dsl/lib/` as `def ... end` groups, so the armour, the chair and
  the willow share them.

## 5. Fine detail, a second pass

- Run `surface-ridges` again at `--coarser 0` (the full fit) on the carved or detailed regions only.
- The short lines become grooves and relief: displacement along valleys, raised beads along ridges,
  or `stroke-sculpt` strokes along them.

## 6. Checks before reporting

The ticket's definition of done carries an acceptance sheet (`expect:` line, checked by
`ixd wt done`). These are hard:
- one closed shell per part unless the sheet says otherwise; no stray components;
- `ixd compare <ticket>` made after the last build, and read by you.

These are measured and put in the review summary with their numbers:
- `ixdar-cli mesh-compare --reference <trellis.obj> --normalize`: Hausdorff and Chamfer distance
  to the reference, as a share of the part's height;
- the share of the reference's major curves (step 3) the build follows;
- the straight segments and bare primitives, from step 4's list.

## 7. Independent judge

Before reporting, a separate judge agent (opus, started by the coordinator, or by you when you are
the coordinator) gets the reference picture, the Trellis mesh's captures and the build's captures
from the same views, and nothing else. It lists every way the build differs from the reference.
A part with any listed difference a viewer would notice is not finished: fix and re-judge. The
user sees only a part the judge passed.

## Report

- the reference and its source;
- the curve captures from steps 2, 3 and 5;
- the build beside the reference (`ixd compare`);
- the step 6 numbers and the judge's verdict.
