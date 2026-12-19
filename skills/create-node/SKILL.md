---
name: create-node
description: >
  Decide whether Ixdar needs a new DSL node or Java class, and add one without duplicating code:
  state the need, search for an existing node by meaning, extend before adding, record the search
  on the ticket, and keep copied blocks out. Use before writing any new @MeshNodeAnnotation node
  or public class under an Ixdar src/main, when a DSL part seems to need a node that is missing,
  and when briefing an agent on a ticket that might add one.
---

# Creating a node (or deciding not to)

Most "missing" nodes are not missing. Agents wrote a `lathe` beside `curve_to_mesh` and a second
torus beside `torus` because the brief named the node to write and the search depended on
guessing its name. `ixd wt done` now refuses both failure modes. This skill is how to pass it
honestly.

## What counts as a missing node

A missing node is a missing **general capability**: an operation no composition of existing nodes
can do on any subject. A specific version of a capability is not a missing node. A blend toward a
fitted shape, piping along a hem, a seam between two panels, a course of stones, a gem cut and a
hair clump are all specific versions. Each is a composition of nodes. Build it as a `def ... end`
group and add it to the DSL library at `ixdar-app/src/main/resources/dsl/lib/`, where `gems.dsl`,
`hair.dsl`, `feathers.dsl` and `masonry.dsl` show the form. Agents are free to add to the
library, and should, so the next subject reuses the group instead of asking for a node. A new
library file for a new subject (`cloth.dsl`) is the normal outcome.

Report a node as missing only when both of these hold:
- the composition you ran fails, with the error or a capture of the wrong geometry;
- the failure is in a general operation you can name without the subject's noun.

## Briefing an agent: state the need, not the node

A brief says what the geometry must do, never which node to write. "The gem needs a faceted
body of revolution whose rows can twist" leaves the agent free to find `curve_to_mesh`; "write a
`lathe` node" does not. When the brief comes from a ticket that already names a node, say that
the name is a guess and the search below decides.

## Method

1. **Write the need as one sentence** about the geometry: what goes in, what comes out, what it
   looks like. No node names.
2. **Split the general concept from the library, before anything else.** A subject (gems, ashlar,
   feathers, a crown) is a recipe built from general operations. Answer these in the plan, up
   front, for every piece:
   - Would the operation make sense on a different subject? A 2D boolean, filling a closed
     curve, splitting faces along lines, merging small faces, a sweep or a scatter is general:
     it may be a node.
   - Is it a recipe for this subject: a cut of gem, a course of stones, a voussoir, a quoin, a
     kind of feather? It is a `def` group in a DSL library (`lib/<subject>.dsl`), built from nodes.
   - Can the node be named without the subject's noun? `ashlar_courses`, `gem_cut` and
     `feather_row` cannot, which is the sign of a recipe written in Java.
   - When the recipe cannot be written in the DSL, name exactly what stops it: a missing general
     operation (a node) or a missing language form (arithmetic, repetition). That is the thing
     to build, not the recipe as a node.
   The plan lists the general nodes, the library groups, and the gap that justifies each node.
3. **Search by meaning, then by word, then in the code.**
   - `uv run ixdar-cli nodes --like "<the sentence>"`, then two more wordings of it. It ranks
     every node by how much its docs say the same thing.
   - `uv run ixdar-cli nodes --search "<word>"` for the one or two words that matter.
   - `uv run ixdar-cli nodes <candidate>` for each close hit: its ports, defaults and the bundled
     DSL files that call it. Read one of those files.
   - A grep of every module's `src/main/java` for the operation itself (the verb, the shape, the
     paper's name for it). A helper class can do the job even when no node exposes it yet.
4. **Choose the first that works**, in this order:
   1. an existing node as it is;
   2. existing nodes composed in the DSL, as a `def ... end` group;
   3. the closest node extended: a new port, a new mode, a profile or closure input;
   4. an existing class exposed as a node;
   5. a new node, only when its inputs and outputs are a different kind of thing from every
      candidate's.
   A node that is broken is fixed (in this ticket when it is in scope, else a ticket of its own),
   never routed around with a parallel node.

   **Prove the composition fails before calling a node missing.** This holds for a gap list in a
   plan or a report as much as for code. Write the DSL composition of existing nodes you tried,
   run it, and show where it falls short: the error, or a capture of the wrong geometry. Without
   that, there is no gap to report. Before writing a composition off, check the forms people
   miss: a field can read another geometry (`input_position(geometry=other)`), and fields take
   arithmetic, so a blend toward another shape is a `set_position` offset multiplied by a weight.
   A boundary taken before a later step (`mesh_to_curve(BOUNDARY)` before `solidify_mesh`) is
   still there to use. Welding is `merge_by_distance` or a bridge.
5. **Record the search on the ticket before writing the code**, one entry per new node id and
   per new public class (a new node's own class is covered by its id):

   ```
   uv run python generate_board.py update <ID> --add-reuse-check "<name>: searched <the --like wordings, --search words and greps>; closest <the nodes or classes found>; <why none fits, and why extending the closest would not do>"
   ```

   Run it in `$REPO_HOME/ixdar-tickets`. Each entry records its own search, for the job that
   one class does (point in polygon, segment intersection, clipping, triangulation): one search
   line pasted onto every class is refused, because a shared search is how an existing
   `EarClipping` went unseen beside a new triangulator. An entry that cannot say why the closest
   code would not extend is the sign to extend it.
6. **Write no copied blocks.** The checkstyle edit hook reports a block that repeats existing code
   (`[DuplicateBlock]`) and a method that may already exist ("did you mean") after every edit.
   Act on each one when it appears: call the existing code, or extract one helper both places use.
7. **Write the docs a searcher will match.** `--like` ranks by a node's description and port docs,
   so they must say what the node makes in the words someone needing it would use, the common
   names included (a torus is also a ring or a donut). Then run `nodes --like` with the sentence
   from step 1: the new or extended node should come first.

## What `ixd wt done` refuses

- A node id or public class under `src/main` that the diff adds and no reuse check names.
- Reuse checks whose search text repeats another entry's.
- A node id the diff adds that no `.dsl` file in the change calls. Ship the DSL that uses it (the
  model it was written for, a library group, or a fixture the launch entry opens), in this
  worktree or the ticket's worktree of another repository.
- Any block the diff adds, main or test source, that repeats code the module or the change already
  has. There is no opt-out. A report that is wrong (two blocks that only look alike) is a bug in
  `hooks/method_index.py`: say so in the report and file a ticket, never reword the code to dodge
  it.

Both run before the build, so they fail in seconds.
