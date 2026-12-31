# Changelog

All notable changes to RoMarionette are documented here (latest release at the top).

<!-- CHANGELOG:TOP -->

## [v0.1.1](https://github.com/rnp6211/RoMarionette/releases/tag/v0.1.1) - 2026-12-31

### Bug Fixes
- **ci:** format release changelog PR body with template sections ([#45](https://github.com/rnp6211/RoMarionette/pull/45)) ([`f46812a`](https://github.com/rnp6211/RoMarionette/commit/f46812a71bc51446c0eeacaa4363f19513f9add2))

### Build, CI & Chores
- **workspace:** clean stale mentions, fix bucket wording, and complete fleet refs ([#46](https://github.com/rnp6211/RoMarionette/pull/46)) ([`7e03849`](https://github.com/rnp6211/RoMarionette/commit/7e03849b8326eab7b320194212d67ba5d2b99d75))

**Full Changelog:** [v0.1.0...v0.1.1](https://github.com/rnp6211/RoMarionette/compare/v0.1.0...v0.1.1)

## [v0.1.0](https://github.com/rnp6211/RoMarionette/releases/tag/v0.1.0) - 2026-12-30

### Features
- **hardware:** n-robot hardware exporter, HIL engine, CI/CD pipeline, and ARM64 parity ([#42](https://github.com/rnp6211/RoMarionette/pull/42)) ([`5623829`](https://github.com/rnp6211/RoMarionette/commit/562382970d5ab8f87be0bf282e82642f38e612bc))
- **chaos:** 6-domain chaos engine, recovery evidence, de-cheated examples, and cross-agent anti-cheat guardrails ([#41](https://github.com/rnp6211/RoMarionette/pull/41)) ([`2af0dd5`](https://github.com/rnp6211/RoMarionette/commit/2af0dd5844bf106a1f1a9b0e20923b2f87965be4))
- **testing:** add expectations, A/B compare, and visual evidence ([#38](https://github.com/rnp6211/RoMarionette/pull/38)) ([`751c2a9`](https://github.com/rnp6211/RoMarionette/commit/751c2a9d4135727f1bad343a3a1f038e61b1a5b8))
- **skills:** add cross-agent skill discovery and sync ([#37](https://github.com/rnp6211/RoMarionette/pull/37)) ([`d224dcc`](https://github.com/rnp6211/RoMarionette/commit/d224dcc56fe1891b5e73763f314d74d0439cb361))
- **core:** complete master plan closure, ROS dogfooding, and TUI clarity ([#36](https://github.com/rnp6211/RoMarionette/pull/36)) ([`67e3b36`](https://github.com/rnp6211/RoMarionette/commit/67e3b365c9c902879f6b02fcec7fa3595228de6c))
- **client:** wire live ROS 2 gateway, switch to pure tsc, and add client audit ([#34](https://github.com/rnp6211/RoMarionette/pull/34)) ([`f72ae06`](https://github.com/rnp6211/RoMarionette/commit/f72ae06c156f09f62f0f474136fceac85e7276f7))
- **client:** add Agent safety watchdog, MarionetteClientHelper, and Field GCS PWA ([#33](https://github.com/rnp6211/RoMarionette/pull/33)) ([`942a177`](https://github.com/rnp6211/RoMarionette/commit/942a177f0014c330c6511134a4161b158108a613))
- **ros:** live two-robot Gazebo E2E, Tier 3 mission, SSoT topics, artifacts & diagnosis ([#32](https://github.com/rnp6211/RoMarionette/pull/32)) ([`77659a6`](https://github.com/rnp6211/RoMarionette/commit/77659a68b6c3641fc87a3391afb655298a15bd56))
- **sim:** add real Gazebo Fortress warehouse_sim, Ros2SimBackend odom/cmd_vel, and live client PWA ([#31](https://github.com/rnp6211/RoMarionette/pull/31)) ([`c4205b4`](https://github.com/rnp6211/RoMarionette/commit/c4205b49cbb879f27f3cd3f8c94e06dbb275e388))
- **docker:** add --marionette-backend=ros2 and ros-e2e compose service ([#29](https://github.com/rnp6211/RoMarionette/pull/29)) ([`95ffa6e`](https://github.com/rnp6211/RoMarionette/commit/95ffa6edf9c8078220a4eea91edc095fe6400d67))
- **tui:** enforce Marionette theme and 100% keyboard tab navigation ([#26](https://github.com/rnp6211/RoMarionette/pull/26)) ([`f6212bf`](https://github.com/rnp6211/RoMarionette/commit/f6212bfbcc14b2a30ef329fda9ef5e5052750560))
- **tui:** role-scoped codegen, default UI launch, and snappy dual robot/client TUI ([#25](https://github.com/rnp6211/RoMarionette/pull/25)) ([`93aa723`](https://github.com/rnp6211/RoMarionette/commit/93aa72339f15599e5827f2909647d0d1ed2a71e5))
- **tui:** polish 5-tab Textual cockpit with interactive tables, theme, and workers ([#24](https://github.com/rnp6211/RoMarionette/pull/24)) ([`f008f9f`](https://github.com/rnp6211/RoMarionette/commit/f008f9f55f4b2019382e8ec3f005a1c67d851c04))
- **core:** add refs extraction, bag-play cmd, 3D-to-2D SVG snapshots, and sparkline ([#23](https://github.com/rnp6211/RoMarionette/pull/23)) ([`4055755`](https://github.com/rnp6211/RoMarionette/commit/4055755e487766d0c38cd4eaf57cc0ccaaf74885))
- **agent:** add 10Hz WS telemetry push loop and Ros2AgentGateway ([#22](https://github.com/rnp6211/RoMarionette/pull/22)) ([`c0a08bf`](https://github.com/rnp6211/RoMarionette/commit/c0a08bf969a5566e766a19d9e891599603daace2))
- **harness:** add sim bridge obstacle ops, isolation_scope, and robotics assertions ([#21](https://github.com/rnp6211/RoMarionette/pull/21)) ([`b2666c8`](https://github.com/rnp6211/RoMarionette/commit/b2666c8d2f4fc69483fd9fd33083cf430f2be8d3))
- **cli:** wire test orchestrator, SSoT coverage, audit rules, and --client-dist ([#20](https://github.com/rnp6211/RoMarionette/pull/20)) ([`a13fde3`](https://github.com/rnp6211/RoMarionette/commit/a13fde3120fc8a291b1a1a3ad83fb09f1299d0f6))
- **ci:** upgrade sample fleet/client and automate Docker Compose E2E in CI ([#18](https://github.com/rnp6211/RoMarionette/pull/18)) ([`8f2cdf4`](https://github.com/rnp6211/RoMarionette/commit/8f2cdf4f3124a74c29c119614bf101c3e9109ec4))
- **agent:** add WS/HTTP control plane, protocol handler, and live uvicorn runner ([#17](https://github.com/rnp6211/RoMarionette/pull/17)) ([`91f7a99`](https://github.com/rnp6211/RoMarionette/commit/91f7a994a9e42c0b6a2a72d5f6af582ec3a7cf4a))
- **examples:** add generic warehouse fleet & client samples with full E2E suite ([#16](https://github.com/rnp6211/RoMarionette/pull/16)) ([`084da2a`](https://github.com/rnp6211/RoMarionette/commit/084da2ab85fe2fe0a1ea1307b638b63346982db4))
- **e2e:** add multi-layout auto-discovery and 4-bucket dogfood suite ([#15](https://github.com/rnp6211/RoMarionette/pull/15)) ([`536b409`](https://github.com/rnp6211/RoMarionette/commit/536b40963c8c33bfab14cba93b90b523b5ccd292))
- **e2e:** add test session orchestrator, JUnit XML, and forensic bundling ([#14](https://github.com/rnp6211/RoMarionette/pull/14)) ([`4f5a45c`](https://github.com/rnp6211/RoMarionette/commit/4f5a45c6eb2fb4b7310b34c4e0c290a110c03c2f))
- **e2e:** add SSoT python codegen, pytest wave ordering, and lazy ROS backend ([#13](https://github.com/rnp6211/RoMarionette/pull/13)) ([`8c1a537`](https://github.com/rnp6211/RoMarionette/commit/8c1a537934861605a70e4813f338941f953a6e15))
- **m4:** wire all remaining CLI commands and add Docker/ROS integration tests ([#12](https://github.com/rnp6211/RoMarionette/pull/12)) ([`f795b1c`](https://github.com/rnp6211/RoMarionette/commit/f795b1cab16f4cfee6643b744dd2b76c519ac46b))
- **m3:** add agent server/gateway, deep profiler hooks, and export bundles ([#11](https://github.com/rnp6211/RoMarionette/pull/11)) ([`363bb8f`](https://github.com/rnp6211/RoMarionette/commit/363bb8fc1210650dbb93f5b4b9da05f9fc74a2fb))
- **m2:** expand auditor, complete 9 core skills, and add MCU/TS codegen ([#10](https://github.com/rnp6211/RoMarionette/pull/10)) ([`bb54b4d`](https://github.com/rnp6211/RoMarionette/commit/bb54b4d529f597bafbd3046c403eceff15bd4b61))
- **m1:** add sim/bag helpers, BaselineDiff, ledger, runner exec, and T1-T3 examples ([#9](https://github.com/rnp6211/RoMarionette/pull/9)) ([`167c23d`](https://github.com/rnp6211/RoMarionette/commit/167c23dff2f12f9e901e0e7a44996423a4bc0481))
- **phase7:** implement chaos proxy and multi-robot hardware exporter ([#8](https://github.com/rnp6211/RoMarionette/pull/8)) ([`840bca1`](https://github.com/rnp6211/RoMarionette/commit/840bca1d4c318e42d4d9fac7aea4e5ba0acd0a75))
- **phase6:** implement agent control lease, mock agent, and client_web skill ([#7](https://github.com/rnp6211/RoMarionette/pull/7)) ([`e4253f9`](https://github.com/rnp6211/RoMarionette/commit/e4253f9a81a391321f02bf90f033bbae372f69f0))
- **phase5:** implement optional 5-tab Textual TUI cockpit ([#6](https://github.com/rnp6211/RoMarionette/pull/6)) ([`85b532d`](https://github.com/rnp6211/RoMarionette/commit/85b532dd6202c75ec5b99353c874ec51969b67f4))
- **phase4:** implement profiler, ring buffer recorder, perception eval, and reporter ([#5](https://github.com/rnp6211/RoMarionette/pull/5)) ([`0896e18`](https://github.com/rnp6211/RoMarionette/commit/0896e18a2da4367af3a5f3774b604baccb3a406c))
- **phase3:** implement sim bridge, wave runner, and pytest fixtures ([#4](https://github.com/rnp6211/RoMarionette/pull/4)) ([`a0c4253`](https://github.com/rnp6211/RoMarionette/commit/a0c4253c721d2fb16349628a2026d074babda118))
- **phase2:** implement static audit supervisor and contract coverage matrix ([#3](https://github.com/rnp6211/RoMarionette/pull/3)) ([`f10a794`](https://github.com/rnp6211/RoMarionette/commit/f10a79493b9a0b287ed24337b6a80be80c8da197))
- **phase1:** implement workspace lifecycle, refs mirror, skills, and ROS codegen ([#2](https://github.com/rnp6211/RoMarionette/pull/2)) ([`6840cc0`](https://github.com/rnp6211/RoMarionette/commit/6840cc0b3625532b979fda1bfe6cfcff00eb3e0d))
- **phase0:** bootstrap repo foundation, Docker dev env, and core schemas ([#1](https://github.com/rnp6211/RoMarionette/pull/1)) ([`dcc52dd`](https://github.com/rnp6211/RoMarionette/commit/dcc52dd02964af83aa902e74dbd19a00f5f33a1e))

### Bug Fixes
- **tui:** fix button markup corruption, testing.md preview, and Client tab cycling ([#27](https://github.com/rnp6211/RoMarionette/pull/27)) ([`a7991d9`](https://github.com/rnp6211/RoMarionette/commit/a7991d9a4cb2fac31e5bb12f07c41bd230b4c59c))
- **agent:** remove future annotations so FastAPI resolves WebSocket type ([#19](https://github.com/rnp6211/RoMarionette/pull/19)) ([`9aa7a9d`](https://github.com/rnp6211/RoMarionette/commit/9aa7a9d1d12e2ff53427f675485d367845c7e2c3))

### Refactors & Performance
- **release:** modernize core, skills, refs, TUI, docs, and release CI for v0.1.0 ([#43](https://github.com/rnp6211/RoMarionette/pull/43)) ([`40ab819`](https://github.com/rnp6211/RoMarionette/commit/40ab819d3d2feb5924367a90bf3a800d54af832a))
- **core:** group core, tui, and tests into domain subpackages ([#39](https://github.com/rnp6211/RoMarionette/pull/39)) ([`f45d15a`](https://github.com/rnp6211/RoMarionette/commit/f45d15af3a6bf9c5378e68ac0fbcf28009975cd2))

### Documentation
- **repo:** refresh bootstrap skeleton, pyproject, README, and ARCHITECTURE ([#35](https://github.com/rnp6211/RoMarionette/pull/35)) ([`97cf5d5`](https://github.com/rnp6211/RoMarionette/commit/97cf5d59e023b1483a1e0137b7ea9319f8708b31))

### Tests
- **examples:** enforce black-box Tier 2, add client contract test, and anti-cheating guardrails ([#28](https://github.com/rnp6211/RoMarionette/pull/28)) ([`c99fa14`](https://github.com/rnp6211/RoMarionette/commit/c99fa1414eeca4f168a3de891f726cbf26d57bf8))

### Build, CI & Chores
- **examples:** add standalone .gitignore, AGENTS.md, and docker-compose.yml ([#30](https://github.com/rnp6211/RoMarionette/pull/30)) ([`1ac5eb1`](https://github.com/rnp6211/RoMarionette/commit/1ac5eb1f8c0485dbbe5ebe2a609f6c0e3306bbdb))
- Initial commit ([`855b1f5`](https://github.com/rnp6211/RoMarionette/commit/855b1f5fb0c8a5e9d0f1bb60ddf23c7190f85d9c))
