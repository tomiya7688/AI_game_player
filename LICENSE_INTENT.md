# License Intent and Distribution Policy

This document explains **why** the project uses different licenses and release
profiles. It is written for humans and does not replace any license text.

If this explanation and an applicable license ever disagree, the actual license
text controls. This applies to that code, model, or asset.

## Current license (changed 2026-12-16)

The project's `LICENSE` is now a personal-use license:

- **Personal use is allowed**: running, studying, testing, and modifying the
  software. This is for one person's own private, non-commercial use.
- **Redistribution (including modified versions) and commercial use are restricted**.
  They require the copyright holder's prior written permission. Ask the copyright holder
  for permission. Conditions may apply.
- Copies of earlier versions released under MIT remain under MIT for those
  copies. The sections below describe the earlier MIT-era policy and are kept
  as history.

The rest of this document explains that earlier policy, which is no longer the
project license for new releases.

## Default Allow / Explicit Exceptions

This project's licensing policy is designed for **both people who use the AI
Game Player and developers who build on it**.

If the only goal were to minimize work for the copyright holder, the simplest
policy would be to prohibit reuse.
That would also cover modification, redistribution, and derivative
work. Permission would then be requested individually. That is intentionally **not**
the goal here.

The preferred direction is:

- allow ordinary use, modification, redistribution, learning, fine-tuning, and
  extension as broadly as practical,
- make the permitted scope predictable so users and developers do not need to
  ask for permission for normal uses,
- use explicit exceptions only where genuinely required.
  Examples are a particular asset, character identity, or model artifact.
  Others are a third-party obligation, safety boundary, or official-status concern.
- explain **why** an exception exists instead of making users infer the author's
  intent from legal text alone.

In short: **default to allowing useful activity, and document narrow exceptions
with their reasons.**

A more restrictive license may still be appropriate for a particular character
or artifact. That choice should be made because the asset needs that boundary.
It should not be made because prohibition is easier for the author to administer.

## Why 1.0.0 is intentionally simple

Version 1.0.0 is intended to be the easiest release to download and inspect.
It should also be easy to modify, redistribute, and use as a base for experimentation.

For that reason, the project-owned 1.0.0 payload was released as a single
MIT-licensed core. (Historical: the current license is the one described in
the next section.)

The 1.0.0 release uses the MIT-licensed Super Icon / すーぱーあいこん player
asset. It does not force the licensing decisions for later character assets
into the first release.

This is not a statement that every future project asset should use MIT.

It is a deliberate usability choice for the first stable release.

## Why later releases may be multi-license

Later releases are expected to contain things such as:

- official pre-trained or fine-tuned model artifacts,
- additional character assets,
- optional runtimes,
- model adapters,
- external or third-party components.

Artificially forcing all of those things into one license would either make
some features impossible to distribute. Otherwise it would force the project to choose licenses
for assets before their intended usage is understood.

Therefore 1.1+ may be a multi-license distribution.

The goal is not to make later releases harder to use. The goal is to let each
artifact use an appropriate license while making the applicable license obvious.

## Wise Misk / 賢者ミスク

Wise Misk is the current development Player Seat occupant.
Its bundled image is declared as **Tomiya Character License v1.0.1**.
The declaration is in
`src/ai_game_player/assets/players/wise_misk/pack.json`.
It includes its upstream commit
and image hash. Development packages include the pack.

The planned 1.0.0 MIT-focused release excludes Wise Misk and replaces it with
Super Icon. That release-specific replacement remains unimplemented. The current
development package therefore does not establish the planned 1.0.0 asset boundary.

The manifest records a license declaration. It does not establish that rights
and redistribution conditions have been independently verified.
Issue #19 retains the unresolved development asset-license acceptance, tracked under #124/#228.
Any future character-license design is a separate decision, and the
1.0.0 exclusion remains in force.

## Super Icon / すーぱーあいこん

Super Icon exists specifically as a broadly reusable MIT-licensed visual asset.

For 1.0.0 it is the default bundled Player Asset Pack.
It lets the first stable release remain easy to redistribute and remix.
This avoids requiring a character-specific license decision.

## Kadoka / Maru

Kadoka and Maru use the Obake License.

They are not included in the 1.0.0 release payload.

This is a release-scope decision, not a relicensing decision.

## Third-party models and runtimes

Third-party artifacts keep their upstream licenses.

The 1.0.0 root executable may automatically acquire required pinned model or
runtime artifacts. It may also verify their hashes/provenance, and present their license
information.

The project does not pretend those artifacts are MIT merely because the
application itself is MIT-licensed.

## What users should see

Users should not need to read a full license every time they choose an asset.

Selection UI should normally show:

- asset/model name,
- license name,
- source/publisher when useful,
- a **Details** action.

Details should show:

- applicable license,
- source,
- version/hash when relevant,
- required notices,
- this human-readable intent explanation when available.

## What this policy is trying to optimize

The policy has four goals:

1. Make 1.0.0 easy to download, redistribute, modify, and learn from.
2. Avoid prematurely forcing character/model assets into unsuitable licenses.
3. Keep later feature development free from an artificial MIT-only constraint.
4. Make every license boundary understandable instead of surprising.

## 1.0 users who remain on 1.0

The project does not promise a parallel MIT-only build for every later release.

Instead, the 1.0 Core is kept deliberately small and extensible.
Later releases publish Update Content Sheets.
They describe feature contracts, dependencies,
licenses, and possible MOD/Feature Pack backport paths.

That lets a user remain on the simple 1.0 base and selectively add later
functionality if they want to do so.
