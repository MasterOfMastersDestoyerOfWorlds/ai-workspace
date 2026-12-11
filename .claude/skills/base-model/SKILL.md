---
name: base-model
description: >
  Judge whether a generated organic mesh (Trellis, Krea-to-Trellis, a DSL build, a scan) is a good
  base model before anything is built on it: segmentation, a rig, a skin, feathers, cloth. Gives
  the criteria (anatomy, landmarks, orientation, topology, scale) and the procedure: a separate
  judge agent compares four-view captures with a real reference and lists defects, and the user
  approves. Use when making or accepting a base mesh for a creature, a body, a head or a skull,
  and when briefing an agent that will.
---

# What makes a good base model

A base model is the mesh every later step builds on. A wrong one wastes every step after it, so
it is judged before anything is built on it. The one who made it does not judge it: a builder
reading its own captures sees what it meant to make. The raven skull passed its builder's check
("skull with a long hooked beak") with the beak pointing the wrong way and no eye sockets.

## What a base model leaves out

A base model is the body alone. Hair, fur, feathers and small pieces (eyebrows, beards, jewellery, buttons, straps, horn tips, claws that are separate pieces)
are left out of it, and are made as their own parts on top. Ask for them to be left out in the
concept prompt ("bald", "plucked", "no feathers", "no accessories"). When the generator puts
them in anyway, take them out of the concept with a masked inpaint, or cut them off the mesh and
close the surface, before judging. A head with a hair cap, or a bird with feathers fused into
its surface, fails criterion 1.

## Criteria

Judge each against a real reference of the subject, never from memory. Use a photo, a museum
specimen or an anatomy plate, from the same view.

1. **Every part, the right kind.** Each part the subject has is present and is that subject's
   part. A bird has a beak, eyes, wings with a bird's wing bones (a fused hand of two or three
   digits, not five fingers), and feet with a bird's toes. Nothing is duplicated, missing or fused
   to a neighbour.
2. **Landmarks read.** The features a viewer finds first can be pointed at in the capture: eye
   sockets or eyes, nostrils, mouth or beak opening, joints. A smooth region where a landmark
   should be is a defect.
3. **Direction and proportion.** Each part points the way the reference does: the beak forward
   and down from the skull, knees and elbows bending the right way, toes forward. Lengths match
   the reference within about 10%: skull to body, wing span, leg length.
4. **Pose and orientation.** The pose suits the next step: a rig wants a neutral pose with the
   limbs apart. The model is stood up the right way (the creature's up is +Z and its front is
   the scene's front), or the report says which way it faces.
5. **Readable surface.** The shape reads at the scale it will be seen. No lumps, noise or bones
   printing through skin that should hide them, and no surfaces melted together.
6. **Usable mesh.** One connected piece per intended part, manifold, at real-world scale. It
   loads in Ixdar without repair warnings.

A part that fails is regenerated on its own: a close-up concept of just that part (a bird skull
seen from the side), then Trellis. Regenerate before patching. Do not hand the whole subject
back to the generator for one bad part.

## Procedure

1. The builder captures four views with `ixdar-cli multiview` (front, side, top, three-quarter;
   `--shading curvature --headlight`), plus a close-up of the head. It saves them under `tmp/`
   with the reference beside them in the same views. For a Trellis (or any image-to-3D) model,
   **always** show the input image it was generated from in the same composite, beside the
   reference: every capture of it shown to the judge or the user includes it, with no exceptions.
2. A separate judge agent, fresh, is given the captures and the reference and nothing else from
   the builder. The judge does not read the builder's description. It goes through the criteria
   one by one and lists each defect with the view it shows in. It passes nothing it cannot point
   at.
3. The builder fixes each listed defect, or regenerates the part, and the judge looks again.
4. The user approves the model. Only then is it segmented (the mesh-segment skill), rigged or
   built on. Until the user approves, the report says "waiting for approval", never "done".
