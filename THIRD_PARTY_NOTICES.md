# Third-party notices

Third-party code, runtimes, models, games, fonts, and assets keep their
upstream licenses. The repository MIT license does **not** relicense them.

This file is the human-facing index. Machine-readable source/version/license
metadata is kept as close as possible to each external artifact.

## Rust crates (core/rust)

Fetched from crates.io and pinned by `core/rust/Cargo.lock`. Direct dependencies:

| Crate | Version | License |
|---|---|---|
| serde | 1.0.230 | MIT OR Apache-2.0 |
| serde_json | 1.0.157 | MIT OR Apache-2.0 |

## Rust crates (native/math_kernel)

Fetched from crates.io and pinned by `native/math_kernel/Cargo.lock` (Issue #775).

| Crate | Version | License | Use |
|---|---|---|---|
| num-bigint | 0.5.1 | MIT OR Apache-2.0 | direct |
| num-integer | 0.1.47 | MIT OR Apache-2.0 | direct |
| num-traits | 0.2.19 | MIT OR Apache-2.0 | direct |
| sha2 | 0.11.3 | MIT OR Apache-2.0 | direct |
| autocfg | 1.5.2 | Apache-2.0 OR MIT | transitive (build) |
| block-buffer | 0.12.3 | MIT OR Apache-2.0 | transitive |
| cfg-if | 1.0.5 | MIT OR Apache-2.0 | transitive |
| const-oid | 0.10.3 | Apache-2.0 OR MIT | transitive |
| cpufeatures | 0.3.2 | MIT OR Apache-2.0 | transitive |
| crypto-common | 0.2.2 | MIT OR Apache-2.0 | transitive |
| digest | 0.11.3 | MIT OR Apache-2.0 | transitive |
| hybrid-array | 0.4.16 | MIT OR Apache-2.0 | transitive |
| libc | 0.2.192 | MIT OR Apache-2.0 | transitive |
| typenum | 1.20.1 | MIT OR Apache-2.0 | transitive |

## Reference games

Pinned CI game sources are declared in `config/e2e_reference_games.json`.

Current declared sources:

| Artifact | Source | License |
|---|---|---|
| 2048 | `gabrielecirulli/2048` | MIT |
| Memory Game | `sen-ltd/memory-game` | MIT |
| RuggRogue code | `tung/ruggrogue` | MIT |
| RuggRogue Urizen 1Bit Tilesets | vurmux, per pinned upstream README | CC0 |
| RuggRogue GohuFont | upstream asset | WTFPL |
| RuggRogue `assets/terminal-8x8.png` | Rust Roguelike Tutorial assets, per pinned upstream README | Terms not established in that README |
| Pygame Tetris | `Owsap/pygame-tetris` | MIT |

CI materializes pinned commits only for testing. Upstream license files and
asset notices must be preserved in the materialized artifact. Before
redistributing the RuggRogue terminal image, determine its rights holder and
applicable terms from the original source; the pinned README alone is not
sufficient to establish those terms.

## Default model candidates

Model source, file, SHA-256, and license metadata are declared in
`config/default_models.json`.

Current declared candidates:

| Profile | Source model | License |
|---|---|---|
| smoke-tiny | `HuggingFaceTB/SmolLM2-135M-Instruct` | Apache-2.0 |
| standard-small | `Qwen/Qwen3.5-2B` | Apache-2.0 |

Model weights keep their upstream licenses and are not relicensed by this
project.

## Bundled inference/runtime dependencies

Any runtime shipped in a release, including the Local Inference Service backend
and native libraries, must have its upstream license and required notices
included in the release bundle.

Runtime candidates are not listed as shipped dependencies until they are
actually selected and bundled.

## Release requirement

Before 1.0.0, the release pipeline must generate or verify a complete inventory
of the artifacts actually included in the distribution. If an artifact requires
attribution, NOTICE text, source offer, or other redistribution material, the
release must include it before publication.

Kadoka/Maru first-party character assets are not third-party; see
`ASSET_LICENSES.md`.


## 1.0.0 acquisition boundary

The 1.0.0 project release artifact does not treat third-party model weights as
MIT project assets.

Current model candidates such as SmolLM2 and Qwen retain Apache-2.0 and are
intended to be acquired automatically on first run for the strict 1.0 release
profile. The application must show the dependency/model license name, verify
the pinned SHA-256/provenance, and keep the upstream license information
available from the UI.

Later distributions may directly bundle official pre-trained/fine-tuned model
artifacts. Such distributions are explicitly multi-license.


## Why third-party licenses stay separate

The project intentionally does not flatten third-party models/runtimes into the
project MIT license. The reasoning behind the 1.0 acquisition model and later
multi-license releases is explained in:

`doc/licensing_rationale.md`
